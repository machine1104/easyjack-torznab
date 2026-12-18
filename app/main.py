#!/usr/bin/env python3
"""EasyJack entry point: Torznab server + state saver + trimmer."""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from easyjack import __version__, config, server, store, trimmer  # noqa: E402
from easyjack.util import log  # noqa: E402


def main():
    store.load()
    threading.Thread(target=store.saver_loop, name="saver", daemon=True).start()
    if config.TRIMMER or config.SPEED_CHECK:
        threading.Thread(target=trimmer.loop, name="trimmer", daemon=True).start()
    log("EasyJack %s in ascolto su :%d | upstream=%s | min seed=%d (sconosciuti: %s) | pack=%s | trimmer=%s | api_key=%s"
        % (__version__, config.PORT, config.ES_BASE, config.MIN_SEEDERS, config.UNKNOWN_SEEDERS,
           config.ALLOW_PACKS, config.TRIMMER, "si" if config.API_KEY else "no"))
    try:
        server.serve()
    finally:
        store.save(force=True)


if __name__ == "__main__":
    main()
