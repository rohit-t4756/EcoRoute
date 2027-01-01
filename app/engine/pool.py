import asyncio
from app.core.config import Settings
from app.engine.worker import EngineWorker
import logging

logger = logging.getLogger(__name__)

class EnginePool:
    """Keeps a fixed number of engine workers running and shares them between the requests.

    Each worker can only handle one command at a time, so a request takes a free worker,
    uses it and then puts it back.

    Attributes:
        settings: The settings of the app.
        workers: Every loaded worker in the pool, both free and busy.
        free: The workers that nobody is using right now. Requests wait here if it is empty.
        tasks: The background tasks that are replacing dead workers. We store them so that
            Python doesn't delete them before they finish.
    """
    def __init__(self, settings: Settings):
        """Creates an empty pool. The workers are only created in start().

        Args:
            settings: The settings of the app.
        """
        self.settings = settings
        self.workers = []
        self.free = asyncio.Queue()
        self.tasks = set()

    async def start(self) -> None:
        """Creates all the workers at the same time and waits until they are loaded.

        Raises:
            OSError: If the engine can't be started.
            RuntimeError: If a worker can't load the map or the energy data.
        """
        await asyncio.gather(*[self.add_worker() for _ in range(self.settings.num_workers)])
    
    async def replace_worker(self) -> None:
        """Keeps trying to create a new worker until it works. Runs in the background.

        The wait doubles after every failure (exponential backoff), up to
        max_worker_retry_delay_seconds.
        """
        delay = 1           # Ig we're using exponential backoff
        while True:
            try:
                await self.add_worker()
                return
            except Exception:
                logger.exception(f"Could not replace engine worker next sleep {delay} seconds.")
                await asyncio.sleep(delay=delay)
                delay = min(delay*2, self.settings.max_worker_retry_delay_seconds)
    
    async def add_worker(self) -> None:
        """Creates one worker and only adds it to the pool after it is fully loaded.

        If the load fails then we kill the worker, otherwise its engine would keep running
        without anyone using it.

        Raises:
            OSError: If the engine can't be started.
            RuntimeError: If the worker can't load the map or the energy data.
        """
        worker = EngineWorker(self.settings)
        await worker.start()

        try:
            await worker.load(self.settings.graph_dir, self.settings.energy_dir)
        except BaseException:
            worker.kill()
            raise
        else:
            self.workers.append(worker)
            await self.free.put(worker)
    
    async def send(self, command: dict) -> dict:
        """Waits for a free worker, sends the command to it and returns the answer.

        If anything goes wrong then we can't trust that worker anymore, so we kill it,
        replace it in the background and raise the error.

        The whole request can take up to route_get_timeout_seconds, and that includes the
        wait for a free worker. If the time runs out while waiting then no worker is killed.

        Args:
            command: The command for the engine. The worker adds the "id" to it.

        Returns:
            The answer of the engine. If its "ok" is False then the engine refused the
            command, but the worker is still fine.

        Raises:
            RuntimeError: If the engine stopped or answered a different command.
            ConnectionError: If the engine stopped before we could send the command.
            TimeoutError: If no worker gets free or the engine doesn't answer in time.
        """
        async with asyncio.timeout(self.settings.route_get_timeout_seconds):
            worker = await self.free.get()

            try:
                answer = await worker.send(command)
            except BaseException:
                logger.exception("Engine worker failed to send, replacing it")
                # Remove this worker from the list of workers and kill it
                self.workers.remove(worker)
                worker.kill()

                # Create a task that will spawn a new worker in the killed worker's place
                task = asyncio.create_task(self.replace_worker())
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

                raise
            else:
                await self.free.put(worker)

            return answer
    
    async def stop(self) -> None:
        """Stops all the workers.

        Cancels the replacements first, so that no new worker gets added while we are stopping.
        """
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await asyncio.gather(*[w.stop() for w in self.workers], return_exceptions=True)

async def main():
    """Sends 10 routes to the pool at the same time, to test it by hand."""
    settings = Settings()
    pool = EnginePool(settings)
    try:
        await pool.start()

        command = {"cmd": "route", "from": [42.248554, -83.7511117], "to": [42.28868515, -83.7102312], "profile": "car_medium_petrol"}
        print(await asyncio.gather(*[pool.send({**command, "id": _}) for _ in range(10)], return_exceptions=True), end="\n\n---------------------------------------------------------------------\n\n")

    finally:
        await pool.stop()

if __name__ == "__main__":
    asyncio.run(main())