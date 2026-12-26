"""CLI for the VLC client."""

import asyncio
import logging
from typing import Annotated

import typer

from .client import Client
from .const import LOGGER
from .exceptions import AIOVLCError
from .model.command import Info, Status

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main(
    *,
    debug: Annotated[
        bool,
        typer.Option("--debug", help="Show debug log messages."),
    ] = False,
) -> None:
    """Control VLC over a telnet connection."""
    if debug:
        logging.basicConfig()
        LOGGER.setLevel(logging.DEBUG)


@app.command()
def client(
    password: Annotated[
        str,
        typer.Option(help="Password of the connection.", prompt=True, hide_input=True),
    ],
    host: Annotated[str, typer.Option(help="Host of the connection.")] = "localhost",
    port: Annotated[int, typer.Option(help="Port of the connection.")] = 4212,
) -> None:
    """Start a client."""
    typer.echo("Starting client")
    try:
        asyncio.run(start_client(password, host, port))
    except KeyboardInterrupt:
        pass
    finally:
        typer.echo("Exiting CLI")


async def start_client(password: str, host: str, port: int) -> None:
    """Start the client."""
    try:
        async with Client(password, host=host, port=port) as vlc_client:
            await vlc_client.login()
            await handle_client(vlc_client)
    except AIOVLCError as err:
        typer.echo(f"Error: {err}")


async def handle_client(vlc_client: Client) -> None:
    """Handle the client calls."""
    while True:
        output = await Status().send(vlc_client)
        typer.echo(f"Received: {output}")
        info_output = await Info().send(vlc_client)
        typer.echo(f"Received: {info_output}")
        await asyncio.sleep(10)
