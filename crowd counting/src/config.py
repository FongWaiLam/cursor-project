from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def load_config(path: Path | None = None) -> dict:
    config_path = path or DEFAULT_CONFIG_PATH
    with open(config_path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    config["zones_file"] = str(PROJECT_ROOT / Path(config.get("zones_file", "zones.json")).name)
    if isinstance(config.get("source"), str) and config["source"].isdigit():
        config["source"] = int(config["source"])
    return config
