import json
import subprocess
from app.core.config import Settings

class EngineWorker:
    def __init__(self, settings: Settings):
        self.process = subprocess.Popen(
            [settings.engine_path, "--quiet", "--serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def send(self, command: dict) -> dict:
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())

    def stop(self) -> None:
        self.process.stdin.close()
        self.process.wait()


if __name__ == "__main__":
    worker = EngineWorker(Settings())

    try:
        out1 = worker.send({"cmd": "prepare", "id": 1, "graph": str(Settings().graph_dir), "energy": str(Settings().energy_dir)})
        print(out1)
        out2 = worker.send({"cmd": "activate", "id": 2, "version": out1['result']['version']})
        print(out2)
        print()
        out3 = worker.send({"cmd": "route", "id": 3, "from": [42.248554, -83.7511117], "to": [42.28868515, -83.7102312], "profile": "car_medium_petrol"})
        for a in out3['result']['routes']:
            print(a["distance_m"], a["time_s"]["mean"])
    finally:
        worker.stop()