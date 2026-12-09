"""Expose the two internal services through fixed development ports."""

import asyncio
from functools import partial


async def copy_stream(source, target):
    while chunk := await source.read(65536):
        target.write(chunk)
        await target.drain()
    target.write_eof()


async def relay(reader, writer, *, host, port):
    remote_writer = None
    try:
        remote_reader, remote_writer = await asyncio.open_connection(host, port)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(copy_stream(reader, remote_writer))
            tasks.create_task(copy_stream(remote_reader, writer))
    except* OSError:
        pass
    finally:
        writer.close()
        if remote_writer:
            remote_writer.close()


async def main():
    database = await asyncio.start_server(partial(relay, host="database", port=5432), "0.0.0.0", 55432)
    sandbox = await asyncio.start_server(partial(relay, host="sandbox", port=8090), "0.0.0.0", 58090)
    async with database, sandbox:
        await asyncio.gather(database.serve_forever(), sandbox.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
