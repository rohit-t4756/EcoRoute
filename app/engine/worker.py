import json
import asyncio
from app.core.config import Settings
from pathlib import Path

# Testing
import time

class EngineWorker:
    """Runs one C++ engine as a subprocess and talks to it using JSON, one line in and one line out.

    It can only handle one command at a time. EnginePool makes sure of that.

    Attributes:
        settings: The settings of the app.
        process: The running engine. It only exists after start().
    """
    def __init__(self, settings: Settings):
        """Stores the settings. It doesn't start the engine.

        Init itself can't be async and awaited, so start() creates the subprocess instead.

        Args:
            settings: The settings of the app.
        """
        self.settings = settings
    
    async def start(self) -> None:
        """Starts the engine. It can't find routes until load() is done.

        Raises:
            OSError: If the engine can't be started, for example because the path is wrong.
        """
        self.process = await asyncio.create_subprocess_exec(
            self.settings.engine_path,
            "--quiet",
            "--serve",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=32 * 1000 * 1000      # longest line allowed: 32MB
        )

    async def stop(self) -> None:
        """Closes the engine's input, which tells it to exit, and then waits for it to finish."""
        self.process.stdin.close()
        await self.process.wait()

    async def send(self, command: dict) -> dict:
        """Sends one command to the engine and returns its answer.

        Args:
            command: The command for the engine. It needs to have an "id".

        Returns:
            The answer of the engine. Its "ok" is False if the engine refused the command.

        Raises:
            RuntimeError: If the engine has stopped or if the answer is for a different command.
            ConnectionError: If the engine stopped before we could send the command.
        """
        self.process.stdin.write((json.dumps(command) + "\n").encode())
        await self.process.stdin.drain()
        line = await self.process.stdout.readline()
        if not line:
            raise RuntimeError("Engine stopped")
        
        line = json.loads(line)
        if line['id'] != command['id']:
            raise RuntimeError("Engine output and command id mismatch")
        
        return line
    
    async def load(self, graph_dir: Path, energy_dir: Path) -> None:
        """Loads the map and the energy data (prepare) and then starts using them (activate).

        Args:
            graph_dir: The folder of the map (graph snapshot).
            energy_dir: The folder of the energy data (energy snapshot).

        Raises:
            RuntimeError: If the engine stopped or refused one of the two commands.
        """
        prepareOutput = await self.send({
            "cmd": "prepare",
            "id": 1,
            "graph": str(graph_dir),
            "energy": str(energy_dir)
        })

        if not prepareOutput["ok"]:
            raise RuntimeError(prepareOutput["error"]["message"])


        activateOutput = await self.send({
            "cmd": "activate",
            "id": 2,
            "version": prepareOutput['result']['version']
        })

        if not activateOutput["ok"]:
            raise RuntimeError(activateOutput["error"]["message"])
    
    def kill(self) -> None:
        """Stops the engine immediately, without letting it finish. Used when the worker is broken."""
        if self.process.returncode is None:    # None = still running
            self.process.kill()


async def main():
    """Loads two workers, sends a route to each and prints how long every step took."""
    settings = Settings()
    t1 = time.time()
    w1 = EngineWorker(settings)
    w2 = EngineWorker(settings)
    t2 = time.time()
    await w1.start()
    await w2.start()
    t3 = time.time()
    try:
        await asyncio.gather(w1.load(settings.graph_dir, settings.energy_dir), w2.load(settings.graph_dir, settings.energy_dir))
        t4 = time.time()
        out3 = await w1.send({"cmd": "route", "id": 3, "from": [42.248554, -83.7511117], "to": [42.28868515, -83.7102312], "profile": "car_medium_petrol"})
        out32 = await w2.send({"cmd": "route", "id": 3, "from": [42.248554, -83.7511117], "to": [42.28868515, -83.7102312], "profile": "car_medium_petrol"})
        t5 = time.time()
        for a in out3['result']['routes']:
            print(a["distance_m"], a["time_s"]["mean"])
        
        for a in out32['result']['routes']:
            print(a["distance_m"], a["time_s"]["mean"])
    finally:
        await asyncio.gather(w1.stop(), w2.stop())
        
    t6 = time.time()
    print(f"Class init: {t2 - t1}")
    print(f"Worker start: {t3 - t2}")
    print(f"Worker load: {t4 - t3}")
    print(f"Worker send: {t5 - t4}")
    print(f"Print and stop: {t6 - t5}")

if __name__ == "__main__":
    asyncio.run(main())