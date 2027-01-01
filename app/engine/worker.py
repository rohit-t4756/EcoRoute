import json
import asyncio
import itertools
from app.core.config import Settings
from pathlib import Path

class EngineWorker:
    """Runs one C++ engine as a subprocess and talks to it using JSON, one line in and one line out.

    It can only handle one command at a time. EnginePool makes sure of that.

    Attributes:
        settings: The settings of the app.
        process: The running engine. It only exists after start().
        ids: Counts up from 1, so that every command gets its own id.
    """
    def __init__(self, settings: Settings):
        """Stores the settings. It doesn't start the engine.

        Init itself can't be async and awaited, so start() creates the subprocess instead.

        Args:
            settings: The settings of the app.
        """
        self.settings = settings
        self.ids = itertools.count(1)
    
    async def start(self) -> None:
        """Starts the engine. It can't find routes until load() is done.

        If engine_config_path is set then the engine reads its settings from that file.

        Raises:
            OSError: If the engine can't be started, for example because the path is wrong.
        """
        args = ["--quiet", "--serve"]
        if self.settings.engine_config_path is not None:
            args += ["--config", self.settings.engine_config_path]

        self.process = await asyncio.create_subprocess_exec(
            self.settings.engine_path,
            *args,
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

        Every command gets a new id here, so that we can check that the answer belongs to it.

        Args:
            command: The command for the engine. If it has an "id" then that gets replaced.

        Returns:
            The answer of the engine. Its "ok" is False if the engine refused the command.

        Raises:
            RuntimeError: If the engine has stopped or if the answer is for a different command.
            ConnectionError: If the engine stopped before we could send the command.
        """
        command = {**command, "id": next(self.ids)}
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
