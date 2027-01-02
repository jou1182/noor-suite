"""The owner's one public HTTPS name for the home (decision of 2026-12-30)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from noor_registry.sso import public_origin

NMIS = Path(__file__).resolve().parents[1]


def test_unset_keeps_loopback_home():
    assert public_origin(None) == ""
    assert public_origin("  ") == ""


def test_bare_https_host_is_kept():
    assert public_origin("https://Noor.Example.org/") == "https://noor.example.org"


@pytest.mark.parametrize("value", [
    "http://noor.example.org",
    "https://noor.example.org:8443",
    "https://noor.example.org/app",
    "https://user@noor.example.org",
    "https://noor.example.org?x=1",
    "noor.example.org",
])
def test_anything_else_refuses_to_start(value):
    with pytest.raises(ValueError):
        public_origin(value)


def test_public_origin_moves_home_host_and_secures_cookies():
    env = dict(os.environ, NOOR_PUBLIC_ORIGIN="https://noor.example.org",
               PYTHONPATH=os.pathsep.join([str(NMIS)] + sys.path))
    out = subprocess.run(  # noqa: S603 - fixed interpreter and argument list
        [sys.executable, "-c",
         "from noor_registry import sso, proxy;"
         "print(sso.HOME_ORIGIN, sso.HOME_HOST, proxy.HOME_HOST, sso.COOKIE_SECURE)"],
        env=env, capture_output=True, text=True, check=True).stdout.split()
    assert out == ["https://noor.example.org", "noor.example.org", "noor.example.org", "True"]
