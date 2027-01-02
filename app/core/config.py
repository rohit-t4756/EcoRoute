from pydantic import Field, DirectoryPath, FilePath
from pydantic_settings import BaseSettings, SettingsConfigDict

# ------------------------------------------------------------------ Engine
class Settings(BaseSettings):
    """All the settings of the app.

    They are read from the environment variables first and then from .env. The ones
    without a default value are required, so the app won't start without them.

    Attributes:
        num_workers: How many engine workers the pool keeps running.
        route_get_timeout_seconds: The longest time a route request is allowed to take. It
            includes the wait for a free worker.
        graph_dir: The folder of the map (graph snapshot) that the engine loads.
        energy_dir: The folder of the energy data (energy snapshot) that the engine loads.
        engine_path: The path of the compiled C++ engine.
        engine_config_path: The engine's own settings file, for example to limit its memory.
            Without it the engine uses its default settings.
        cors_origins: The frontend address that is allowed to call the API.
        max_worker_retry_delay_seconds: The longest wait between two tries at replacing
            a dead worker.
    """
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # <variable> : <data type> = <default value>
    num_workers:                            int                 = Field(default=2, ge=1)
    route_get_timeout_seconds:              float               = Field(default=30, gt=0.0)
    graph_dir:                              DirectoryPath
    energy_dir:                             DirectoryPath
    engine_path:                            FilePath
    engine_config_path:                     FilePath | None     = None
    cors_origins:                           str                 = "http://localhost:5173"
    max_worker_retry_delay_seconds:         float               = Field(default=30, gt=0.0)

if __name__ == "__main__":
    print(Settings())