import json
import asyncio
from app.core.config import Settings

class EngineWorker:
    def __init__(self, settings: Settings):
        '''
            Init itself can't be asynced and awaited, so we need to have a different function create the subprocess. We store that in start(self).
        '''
        self.settings = settings
    
    async def start(self) -> None:
        '''
            The function that starts a worker and awaits for it.
        '''
        self.process = await asyncio.create_subprocess_exec(
            self.settings.engine_path,
            "--quiet",
            "--serve",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=32 * 1000 * 1000      # longest line allowed: 32MB
        )

    async def send(self, command: dict) -> dict:
        self.process.stdin.write((json.dumps(command) + "\n").encode())
        await self.process.stdin.drain()
        return json.loads(await self.process.stdout.readline())

    async def stop(self) -> None:
        self.process.stdin.close()
        await self.process.wait()

async def main():
    worker = EngineWorker(Settings())
    await worker.start()
    try:
        out1 = await worker.send({"cmd": "prepare", "id": 1, "graph": str(Settings().graph_dir), "energy": str(Settings().energy_dir)})
        print(out1)
        out2 = await worker.send({"cmd": "activate", "id": 2, "version": out1['result']['version']})
        print(out2)
        print()
        out3 = await worker.send({"cmd": "route", "id": 3, "from": [42.248554, -83.7511117], "to": [42.28868515, -83.7102312], "profile": "car_medium_petrol"})
        for a in out3['result']['routes']:
            print(a["distance_m"], a["time_s"]["mean"])
    finally:
        await worker.stop()

if __name__ == "__main__":
    asyncio.run(main())