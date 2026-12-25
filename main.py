import sys
from os import getenv
from pathlib import Path
from shutil import copyfile


def main() -> int:
    prediction = Path(getenv('MAKEFUN_BOT_DIR', '/bot')) / 'PREDICTED.json'
    destination = Path(getenv('MAKEFUN_OUTPUT_DIR', '/output')) / prediction.name
    try:
        destination.parent.mkdir(exist_ok=True, parents=True)
        copyfile(prediction, destination)
    except OSError as error:
        print(f'Could not copy {prediction.name}: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
