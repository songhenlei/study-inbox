import json
from pathlib import Path
from core.store import Store

if __name__ == '__main__':
    root = Path(__file__).resolve().parent.parent
    store = Store(root / 'server' / 'tasks.sqlite3')
    for task in json.loads((root / 'samples' / 'tasks.json').read_text(encoding='utf-8')):
        store.upsert(task)
    print(f'{len(store.list())} tasks stored')
