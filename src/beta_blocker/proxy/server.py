"""Runs mitmproxy in a background thread and manages its CA certificate."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

from mitmproxy import options
from mitmproxy.tools.dump import DumpMaster

from ..config import config_path
from .addon import BetaBlockerAddon
from .media import MediaCensor

log = logging.getLogger(__name__)


def _ipv6_loopback_available() -> bool:
    import socket

    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


def confdir() -> Path:
    """Where mitmproxy keeps the CA key and certificate."""
    return config_path().parent / "mitm"


def ca_cert_path() -> Path:
    return confdir() / "mitmproxy-ca-cert.pem"


class ProxyServer:
    """A local intercepting proxy. `start()` returns once it is listening (or raises)."""

    def __init__(self, censor: MediaCensor, port: int, host: str = "127.0.0.1",
                 ignore_hosts: list[str] | None = None, conf: Path | None = None,
                 ssl_insecure: bool = False, transparent_port: int | None = None,
                 extra_options: dict | None = None, on_censored=None, on_notice=None):
        self.censor = censor
        self.host = host
        self.port = port
        self.ignore_hosts = list(ignore_hosts or [])
        self.conf = conf or confdir()
        self.ssl_insecure = ssl_insecure
        self.transparent_port = transparent_port
        self.extra_options = extra_options or {}
        self.addon = BetaBlockerAddon(censor, on_censored, on_notice, self.ignore_hosts,
                                      self.conf.parent / "passthrough.txt")
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._master: DumpMaster | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._stopping = False
        self.died = threading.Event()
        """Set if the proxy stops on its own (not through `stop()`)."""

    def start(self, timeout: float = 20.0) -> None:
        self.conf.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(target=self._run, name="proxy", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("proxy did not start in time")
        if self._error is not None:
            raise RuntimeError(f"proxy failed to start: {self._error}") from self._error
        log.info("proxy listening on %s:%d (CA: %s)", self.host, self.port, ca_cert_path())

    def _run(self) -> None:
        async def main() -> None:
            self._loop = asyncio.get_running_loop()
            opts = options.Options(listen_host=self.host, listen_port=self.port,
                                   confdir=str(self.conf), ignore_hosts=self.ignore_hosts,
                                   ssl_insecure=self.ssl_insecure, **self.extra_options)
            if self.transparent_port:
                # The regular listener stays; firewall-redirected traffic arrives on these.
                modes = [f"regular@{self.host}:{self.port}",
                         f"transparent@127.0.0.1:{self.transparent_port}"]
                if _ipv6_loopback_available():
                    modes.append(f"transparent@::1:{self.transparent_port}")
                opts.update(mode=modes)
            self._master = DumpMaster(opts, with_termlog=False, with_dumper=False)
            # Redirected connections carry the machine's own (possibly global IPv6) address as the
            # source; the default would kill them. We only listen on loopback, so this is safe.
            self._master.options.update(block_global=False)
            self._master.addons.add(self.addon)
            runner = asyncio.create_task(self._master.run())
            # Wait for the listener to come up (or the master to die) before reporting ready.
            for _ in range(200):
                if runner.done() or self._listening():
                    break
                await asyncio.sleep(0.05)
            if runner.done() and runner.exception():
                self._error = runner.exception()
            self._ready.set()
            try:
                await runner
            except Exception:
                log.exception("proxy stopped unexpectedly")

        try:
            asyncio.run(main())
        except BaseException as exc:  # startup errors surface through start()
            self._error = self._error or exc
        finally:
            self._ready.set()
            if not self._stopping:
                self.died.set()

    def _listening(self) -> bool:
        try:
            servers = self._master.addons.get("proxyserver").servers  # type: ignore[union-attr]
            return any(s.is_running for s in servers)
        except Exception:
            return False

    def stop(self) -> None:
        self._stopping = True
        if self._loop is not None and self._master is not None:
            try:
                self._loop.call_soon_threadsafe(self._master.shutdown)
            except RuntimeError:  # loop already closed: the proxy is gone
                pass
        if self._thread is not None:
            self._thread.join(5)
