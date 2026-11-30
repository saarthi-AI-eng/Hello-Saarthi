import { useEffect, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api } from '../lib/api';

type Summary = {
    sampleSize: number;
    helpfulRate: number | null;
    annotations: number;
    definition: string;
    daily: { date: string; helpful: number; notHelpful: number }[];
};

export default function FeedbackSummary() {
    const [params, setParams] = useSearchParams();
    const start = params.get('start') || '';
    const end = params.get('end') || '';
    const periodKey = `${start}/${end}`;
    const reversed = !!start && !!end && start > end;
    const rangeError = 'Choose an end date on or after the start date.';
    const [revision, setRevision] = useState(0);
    const requestKey = `${periodKey}/${revision}`;
    const [result, setResult] = useState<{ key: string; data?: Summary; error?: string } | null>(null);
    const [invalidDraft, setInvalidDraft] = useState<string | null>(null);
    const current = result?.key === requestKey ? result : null;
    const data = current?.data;
    const loading = !reversed && !current;
    const error = reversed || invalidDraft === periodKey ? rangeError : current?.error;
    const periodLabel = start && end ? `${start} to ${end}`
        : start ? `${start} onward` : end ? `Through ${end}` : 'All dates';

    useEffect(() => {
        if (reversed) return;
        let active = true;
        api.get<Summary>('/product/feedback-summary', {start, end})
            .then(data => { if (active) setResult({key: requestKey, data}); })
            .catch(err => {
                if (active) setResult({key: requestKey, error: err instanceof Error ? err.message : 'Could not load feedback.'});
            });
        return () => { active = false; };
    }, [start, end, requestKey, reversed]);

    function selectPeriod(from: string, to: string) {
        setInvalidDraft(null);
        const next = new URLSearchParams(params);
        if (from) next.set('start', from);
        else next.delete('start');
        if (to) next.set('end', to);
        else next.delete('end');
        if (next.toString() !== params.toString()) setParams(next);
        else setRevision(previous => previous + 1);
    }

    function applyPeriod(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const start = String(fields.get('start') || '');
        const end = String(fields.get('end') || '');
        if (start && end && start > end) {
            setInvalidDraft(periodKey);
            return;
        }
        selectPeriod(start, end);
    }

    function download() {
        if (!data || error) return;
        const url = URL.createObjectURL(new Blob([JSON.stringify({start, end, ...data}, null, 2)],
            { type: 'application/json' }));
        const link = document.createElement('a');
        link.href = url;
        link.download = 'feedback-report.json';
        link.click();
        URL.revokeObjectURL(url);
    }

    return (
        <section>
            <h2>Student feedback</h2>
            <form key={periodKey} className="review-filters" onSubmit={applyPeriod}>
                <label>From<input name="start" type="date" defaultValue={start} /></label>
                <label>To<input name="end" type="date" defaultValue={end} /></label>
                <div className="review-actions">
                    <button type="submit">Apply dates</button>
                    {(start || end) && <button type="button" onClick={() => selectPeriod('', '')}>Clear dates</button>}
                </div>
            </form>
            {error && <p role="alert">{error}</p>}
            {loading ? <p role="status">Loading selected period…</p> : data && <>
                <p>Reporting period (UTC) · {periodLabel}</p>
                <p>{data.sampleSize} rated answers · Helpful: {data.helpfulRate === null
                    ? 'Not measured' : `${(data.helpfulRate * 100).toFixed(1)}%`} · {data.annotations} instructor annotations</p>
                <p>{data.definition}</p>
                {!!data.daily.length && <div className="product-table"><table>
                    <thead><tr><th>Date</th><th>Helpful</th><th>Needs improvement</th></tr></thead>
                    <tbody>{data.daily.map(row => <tr key={row.date}>
                        <td>{row.date}</td><td>{row.helpful}</td><td>{row.notHelpful}</td>
                    </tr>)}</tbody>
                </table></div>}
                {!data.sampleSize && <p>No ratings in this period.</p>}
                <button type="button" disabled={!!error} onClick={download}>Export selected feedback totals</button>
            </>}
        </section>
    );
}
