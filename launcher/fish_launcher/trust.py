"""Verified TLS defaults for interpreters frozen without a platform CA store."""
from __future__ import annotations

import os
import ssl
import sys
from pathlib import Path

from .errors import LauncherError


def bundled_ca_file() -> Path:
    if getattr(sys, "_MEIPASS", None):
        path = Path(sys._MEIPASS) / "certifi/cacert.pem"
    else:
        import certifi
        path = Path(certifi.where())
    if not path.is_file():
        raise LauncherError(f"Bundled TLS trust roots are missing: {path}", stage="tls_trust",
                            hint="Reinstall the native package; its build must collect certifi/cacert.pem.")
    return path.resolve()


def configure_frozen_tls() -> Path | None:
    """Keep platform/explicit trust; use bundled roots if frozen defaults are empty.

    SSL_CERT_FILE is set internally so urllib's default contexts and frozen child
    processes use the same verified trust source. No verification is disabled.
    """
    if not getattr(sys, "frozen", False):
        return None
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return None
    try:
        context = ssl.create_default_context()
        if context.get_ca_certs():
            return None
        path = bundled_ca_file()
        context = ssl.create_default_context(cafile=str(path))
        if not context.get_ca_certs():
            raise ValueError("the bundled CA store contains no trust roots")
    except LauncherError:
        raise
    except (OSError, ValueError, ssl.SSLError) as exc:
        raise LauncherError(f"Cannot configure verified TLS trust: {exc}", stage="tls_trust",
                            hint="Reinstall the native package with the maintained certifi CA bundle.") from exc
    os.environ["SSL_CERT_FILE"] = str(path)
    return path
