#!/usr/bin/env python3
"""Count how many project files reference each archetype.

    python3 Data/scripts/archetype_usage.py

Lists every archetype (unused ones show 0) with its fields, its total file
count and the count per project. Read-only.
"""
import json

import catalog


def usage(db):
    """{archetype_id: {project name: file count}} for every archetype."""
    counts = {row['archetype_id']: {} for row in db.execute('SELECT archetype_id FROM archetypes')}
    for project in catalog.projects(db):
        q = catalog.identifier(project['table_name'])
        for archetype_id, n in db.execute(f'SELECT lower(archetype_id), count(*) FROM {q} GROUP BY 1'):
            counts.setdefault(archetype_id, {})[project['name']] = n
    return counts


def main():
    with catalog.connect(readonly=True) as db:
        counts = usage(db)
        for row in db.execute('SELECT * FROM archetypes ORDER BY name COLLATE NOCASE'):
            fields = json.loads(row['fields_json'])
            shape = ' × '.join(f"{f['name']} ({'/'.join(f['options'])})" for f in fields) or 'no fields'
            per = counts[row['archetype_id']]
            print(f"{row['name']}: {sum(per.values())} files  [{shape}]  {row['archetype_id']}")
            for name, n in sorted(per.items()):
                print(f'    {name}: {n}')


if __name__ == '__main__':
    main()
