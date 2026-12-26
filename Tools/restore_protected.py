"""Read or restore a protection set even when the working profile is unavailable."""
from argparse import ArgumentParser
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Backend.Foundation.protection import Vault, recover


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('action', choices=('list', 'verify', 'restore', 'extract'))
    parser.add_argument('--version', help='Full manifest name from list. Defaults to latest for recovery.')
    parser.add_argument('--also', type=Path, help='Additional source of healthy files during a full restore')
    parser.add_argument('--to', type=Path, help='New destination, never an existing file or folder')
    parser.add_argument('--file', help='Relative name inside the selected version for extract')
    args = parser.parse_args()
    if args.action in ('restore', 'extract') and not args.to:
        parser.error('Choose a new destination with --to.')
    if args.action == 'extract' and not args.file:
        parser.error('Select a file with --file.')
    try:
        vault = Vault.open(args.repository.absolute())
        if args.action == 'list':
            result = vault.history() if not args.version else sorted(vault.manifest(args.version)['files'])
        elif args.action == 'verify':
            result = vault.verify(args.version) if args.version else dict(verified=vault.verify_all())
        elif args.action == 'extract':
            result = str(vault.extract(args.version, args.file, args.to.absolute()))
        else:
            others = [Vault.open(args.also.absolute())] if args.also else []
            result = recover(vault, args.version, args.to.absolute(), others)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
