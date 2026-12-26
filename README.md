# aiovlc

<p align="center">
  <a href="https://github.com/MartinHjelmare/aiovlc/actions/workflows/ci.yml?query=branch%3Amain">
    <img src="https://img.shields.io/github/actions/workflow/status/MartinHjelmare/aiovlc/ci.yml?branch=main&label=CI&logo=github&style=flat-square" alt="CI Status" >
  </a>
  <a href="https://aiovlc.readthedocs.io">
    <img src="https://img.shields.io/readthedocs/aiovlc.svg?logo=read-the-docs&logoColor=fff&style=flat-square" alt="Documentation Status">
  </a>
  <a href="https://codecov.io/gh/MartinHjelmare/aiovlc">
    <img src="https://img.shields.io/codecov/c/github/MartinHjelmare/aiovlc.svg?logo=codecov&logoColor=fff&style=flat-square" alt="Test coverage percentage">
  </a>
</p>
<p align="center">
  <a href="https://github.com/astral-sh/uv">
    <img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json" alt="uv">
  </a>
  <a href="https://github.com/astral-sh/ruff">
    <img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json" alt="Ruff">
  </a>
  <a href="https://github.com/j178/prek">
    <img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/j178/prek/master/docs/assets/badge-v0.json" alt="prek">
  </a>
</p>
<p align="center">
  <a href="https://pypi.org/project/aiovlc/">
    <img src="https://img.shields.io/pypi/v/aiovlc.svg?logo=python&logoColor=fff&style=flat-square" alt="PyPI Version">
  </a>
  <img src="https://img.shields.io/pypi/pyversions/aiovlc.svg?style=flat-square&logo=python&amp;logoColor=fff" alt="Supported Python versions">
  <img src="https://img.shields.io/pypi/l/aiovlc.svg?style=flat-square" alt="License">
</p>

---

**Documentation**: <a href="https://aiovlc.readthedocs.io" target="_blank">https://aiovlc.readthedocs.io </a>

**Source Code**: <a href="https://github.com/MartinHjelmare/aiovlc" target="_blank">https://github.com/MartinHjelmare/aiovlc </a>

---

Control VLC over telnet connection using asyncio

## Installation

Install this via pip (or your favourite package manager):

`pip install aiovlc`

## Usage

```python
from aiovlc.client import Client


async def print_status() -> None:
    async with Client("password", host="localhost", port=4212) as vlc_client:
        await vlc_client.login()
        print(await vlc_client.status())
```

The [usage docs](https://aiovlc.readthedocs.io/en/latest/usage.html) have a full example and show how to use the CLI.

## Credits

[![Copier](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/copier-org/copier/master/img/badge/badge-grayscale-inverted-border-orange.json)](https://github.com/copier-org/copier)

This package was created with
[Copier](https://copier.readthedocs.io/) and the
[browniebroke/pypackage-template](https://github.com/browniebroke/pypackage-template)
project template.
