from pydantic import Field, DirectoryPath, FilePath
from pydantic_settings import BaseSettings, SettingsConfigDict

# ------------------------------------------------------------------ Engine
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # <variable> : <data type> = <default value>
    num_workers:                int             = Field(default=2, ge=1)
    route_timeout_seconds:      float           = Field(default=30, gt=0.0)
    graph_dir:                  DirectoryPath
    energy_dir:                 DirectoryPath
    engine_path:                FilePath
    cors_origins:               str             = "http://localhost:5173"

if __name__ == "__main__":
    print(Settings())