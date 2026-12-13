"""Prepare validated Product evidence; never generate human ratings or claim KPI success.

python -m eval.prepare_product_run --answers answers.jsonl --title Baseline \
    --dataset domain-v1 --model configured-model --out eval/reports/product-baseline.json
"""
import argparse
import csv
import json
import subprocess
from pathlib import Path
from saarthi_backend.schema.evaluation_schemas import Run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('answers', 'title', 'dataset', 'model', 'out'):
        parser.add_argument('--'+field, required=True)
    parser.add_argument('--timings', help='CSV: task,participant,manualSeconds,saarthiSeconds')
    parser.add_argument('--coding', help='JSON list: id,passed,evidence')
    parser.add_argument('--regression', help='Existing eval/run_eval.py JSON report')
    parser.add_argument('--protocol', default='', help='Text file documenting the study protocol')
    parser.add_argument('--commit', default=None)
    args = parser.parse_args()
    cases = [json.loads(line) for line in Path(args.answers).read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    timings = []
    if args.timings:
        with open(args.timings, encoding='utf-8-sig', newline='') as handle:
            timings = list(csv.DictReader(handle))
    def read_json(path, default):
        return json.loads(Path(path).read_text(encoding='utf-8-sig')) if path else default
    run = Run(title=args.title, dataset=args.dataset, model=args.model,
              commit=args.commit or subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip(),
              cases=cases, timings=timings, codeCases=read_json(args.coding, []),
              regression=read_json(args.regression, {}),
              protocol=Path(args.protocol).read_text(encoding='utf-8') if args.protocol else '')
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(run.model_dump_json(indent=2), encoding='utf-8')
    print(f'Validated {len(run.cases)} answers. Import {out} in Admin Platform analytics; independent ratings are still required.')


if __name__ == '__main__':
    main()
