#!/usr/bin/env python3
"""Publish selected Willie JSON fields as atomic Node Exporter textfiles."""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time


def quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('\n', '\\n').replace('"', '\\"') + '"'


def sample(name, value, **labels):
    label_set = ','.join(f'{key}={quote(label)}' for key, label in labels.items())
    return f'{name}' + ('{' + label_set + '}' if labels else '') + f' {value}\n'


METRIC_HELP = {
    'willie_status_collected_timestamp_seconds': 'Unix time of the latest published status report.',
    'willie_verify_collected_timestamp_seconds': 'Unix time of the latest published verification report.',
    'willie_verify_result': 'Verification outcome (0 OK, 1 warning, 2 error).',
    'willie_vm_backup_present': 'Whether the status report found a VM backup.',
    'willie_vm_backup_age_seconds': 'Age of the latest VM backup when status was collected.',
    'willie_storage_pool_used_percent': 'Proxmox storage pool utilization as a percentage.',
}


def exposition(rows):
    families = {}
    for row in rows:
        metric = row.split(' ', 1)[0].split('{', 1)[0]
        families.setdefault(metric, []).append(row)
    return ''.join(
        f'# HELP {metric} {METRIC_HELP[metric]}\n# TYPE {metric} gauge\n' + ''.join(samples)
        for metric, samples in families.items()
    )


def render(mode, report):
    rows = [sample(f'willie_{mode}_collected_timestamp_seconds', int(time.time()))]
    if mode == 'verify':
        status = report['status']
        if report.get('action') != 'verify' or status not in ('ok', 'warning', 'error'):
            raise ValueError('expected a completed Willie verify report')
        rows.append(sample('willie_verify_result', ('ok', 'warning', 'error').index(status)))
        return exposition(rows)

    if not isinstance(report.get('modules'), dict) or 'proxmox_vm' not in report:
        raise ValueError('expected a Willie status report')
    for vm in report['proxmox_vm']:
        vmid = int(vm['vmid'])
        latest = vm.get('latest_backup') or {}
        age = latest.get('age_days')
        rows.append(sample('willie_vm_backup_present', int(bool(latest)), vmid=vmid))
        if isinstance(age, (int, float)) and math.isfinite(age):
            rows.append(sample('willie_vm_backup_age_seconds', round(age * 86400), vmid=vmid))
    for disk in report.get('disk', []):
        name = disk['what']
        if name.startswith(('LVM thin pool ', 'ZFS pool ')):
            pct = float(disk['used_percent'])
            if math.isfinite(pct):
                rows.append(sample('willie_storage_pool_used_percent', pct, pool=name))
    return exposition(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['status', 'verify'])
    parser.add_argument('directory', type=Path, help='Node Exporter textfile directory')
    args = parser.parse_args()
    temp_path = None
    try:
        content = render(args.mode, json.load(sys.stdin))
        with tempfile.NamedTemporaryFile(mode='w', dir=args.directory, delete=False) as out:
            temp_path = Path(out.name)
            os.fchmod(out.fileno(), 0o644)
            out.write(content)
        temp_path.replace(args.directory / f'willie-{args.mode}.prom')
    except (OSError, ValueError, TypeError, KeyError) as error:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        parser.exit(1, f'Cannot publish Willie metrics: {error}\n')


if __name__ == '__main__':
    main()
