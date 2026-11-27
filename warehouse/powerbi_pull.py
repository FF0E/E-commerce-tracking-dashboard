"""Simulate a Power BI import: read the reporting database the way an import-mode refresh would.

It opens the reporting database read-only (as a BI tool's reader would), runs every report query,
prints the results with the "data as of" time, and can save them as Markdown evidence.

    python3 -m warehouse.powerbi_pull --database ecommerce_demo
    python3 -m warehouse.powerbi_pull --database ecommerce_demo --evidence docs/evidence/powerbi-pull.md
"""
import argparse
import os

from .reports import REPORTS, run_report, status
from .sweep import Config


def table(columns, rows):
    widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c)) for i, c in enumerate(columns)]
    line = lambda values: '| ' + ' | '.join(str(v).ljust(w) for v, w in zip(values, widths)) + ' |'
    return '\n'.join([line(columns), '|' + '|'.join('-' * (w + 2) for w in widths) + '|'] + [line(r) for r in rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--database')
    parser.add_argument('--evidence', help='Write the results to this Markdown file.')
    args = parser.parse_args()
    if args.database:
        os.environ['DB_NAME'] = args.database
    config = Config()
    info = status(config)
    if not info['ready']:
        raise SystemExit(info['message'])
    out = ['# Power BI pull from the reporting database', '',
           'Reporting database `%s`, refreshed by sweep %s, data as of %s UTC (%s fact rows).' % (
               config.reporting_path.name, info['refresh']['sweep_id'], info['refresh']['data_as_of'], info['refresh']['fact_rows']), '']
    for name in REPORTS:
        report = run_report(config, name)
        out += ['## ' + report['title'], '', table(report['columns'], report['rows']), '']
    out += ['## How DuckDB stores the fact table (columnar, compressed per column)', '',
            table(['Column', 'Compression', 'Segments'], info['storage']), '']
    text = '\n'.join(out)
    print(text)
    if args.evidence:
        with open(args.evidence, 'w') as handle:
            handle.write(text + '\n')


if __name__ == '__main__':
    main()
