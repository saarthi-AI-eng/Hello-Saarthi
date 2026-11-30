import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useSearchParams } from 'react-router-dom';
import { useAuthStore } from '../stores/auth.store';
import { api, type CourseResponse, type PaginatedResponse } from '../lib/api';
import { usePageTitle } from '../lib/usePageTitle';
import type { SavedSolution } from '../components/SolutionWorkspace';
import './Product.css';

export default function Submissions() {
    usePageTitle('Coding submissions');
    const [params, setParams] = useSearchParams();
    const selected = Number(params.get('submission')) || 0;
    const course = params.get('course') ?? '';
    const role = useAuthStore((state) => state.user?.role);
    const allowed = role === 'teacher' || role === 'admin';
    const [rows, setRows] = useState<SavedSolution[]>([]);
    const [courses, setCourses] = useState<CourseResponse[]>([]);
    const [comment, setComment] = useState('');
    const [loadError, setLoadError] = useState('');
    const [saveError, setSaveError] = useState('');
    const [notice, setNotice] = useState('');
    const [busy, setBusy] = useState(false);
    const [loading, setLoading] = useState(true);
    const [draftSelection, setDraftSelection] = useState(selected);
    const detail = useRef<HTMLElement>(null);
    const queue = useRef<HTMLElement>(null);
    const active = rows.find((row) => row.id === selected);
    const activeId = active?.id;
    if (draftSelection !== selected) {
        setDraftSelection(selected);
        setComment('');
        setNotice('');
        setSaveError('');
    }

    const load = useCallback(async () => {
        setLoading(true);
        setLoadError('');
        try {
            setRows(await api.get<SavedSolution[]>('/product/solutions'));
        } catch {
            setLoadError('Could not load submissions. Check your connection and try again.');
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        if (!allowed) return;
        void load();
        api.get<PaginatedResponse<CourseResponse>>('/courses', { limit: 100 })
            .then((result) => setCourses(result.items)).catch(() => { /* The queue still works without course labels. */ });
    }, [allowed, load]);

    useEffect(() => {
        if (!activeId || !window.matchMedia('(max-width: 800px)').matches) return;
        detail.current?.focus({ preventScroll: true });
        detail.current?.scrollIntoView({ block: 'nearest' });
    }, [activeId]);

    if (!allowed) return <Navigate to="/code-lab" replace />;

    const filtered = rows.filter((row) => !course || String(row.course) === course);
    const courseName = (id: number) => courses.find((item) => Number(item.id) === id)?.title ?? `Course ${id}`;

    function changeSelection(courseId: string, submissionId?: number) {
        const next = new URLSearchParams();
        if (courseId) next.set('course', courseId);
        if (submissionId) next.set('submission', String(submissionId));
        setParams(next);
        setComment('');
        setNotice('');
        setSaveError('');
    }

    async function save(event: React.FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (!active || !comment.trim() || busy) return;
        setBusy(true);
        setSaveError('');
        setNotice('');
        try {
            const updated = await api.post<SavedSolution>(`/product/solutions/${active.id}/feedback`, { comment });
            setRows((previous) => previous.map((row) => row.id === updated.id ? updated : row));
            setComment('');
            setNotice('Feedback saved and student notified.');
        } catch (error) {
            setSaveError(error instanceof Error ? error.message : 'Could not send feedback. Try again.');
        } finally {
            setBusy(false);
        }
    }

    return <main className="product-page">
        <header><p className="eyebrow">Teaching workspace</p><h1>Coding submissions</h1><p>Open a submitted version and send feedback to the student.</p></header>
        <div className="review-filters"><label>Course<select value={course} disabled={busy} onChange={(event) => changeSelection(event.target.value)}>
            <option value="">All authorized courses</option>
            {courses.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select></label></div>
        {loading ? <p role="status">Loading submissions…</p> : loadError ? <div><p role="alert">{loadError}</p><button type="button" onClick={() => void load()}>Retry</button></div> : <div className={`review-columns${active ? ' has-active-review' : ''}`}>
            <section ref={queue} tabIndex={-1} aria-label="Submission queue">
                <h2>Submissions ({filtered.length})</h2>
                {filtered.length === 0 ? <p>{course ? 'No submissions from this course.' : 'Submitted student work will appear here.'}</p> : filtered.map((row) => <button type="button" className="review-row" key={row.id} aria-pressed={row.id === selected} disabled={busy} onClick={() => changeSelection(course, row.id)}>
                    <strong>{row.data.title}</strong><span>{courseName(row.course)}</span>
                    <span>Version #{row.id} · {row.data.language} · {new Date(row.created).toLocaleString()}</span>
                    <span className="submission-status">{row.data.feedback.length ? 'Reviewed' : 'Awaiting feedback'}</span>
                </button>)}
            </section>
            <section ref={detail} className="review-detail" tabIndex={-1} aria-label="Submission details">
                {active ? <>
                    <button type="button" className="review-back" disabled={busy} onClick={() => {
                        changeSelection(course);
                        requestAnimationFrame(() => queue.current?.focus());
                    }}>Back to submissions</button>
                    <h2>{active.data.title}</h2><p>{courseName(active.course)} · {active.data.language} · Version #{active.id}</p>
                    <pre className="submission-code" tabIndex={0} aria-label="Submitted code"><code>{active.data.code}</code></pre>
                    {active.data.feedback.length > 0 && <><h3>Previous feedback</h3>{active.data.feedback.map((item, index) => <blockquote className="review-correction" key={`${item.at}-${index}`}>{item.comment}</blockquote>)}</>}
                    <form onSubmit={save}>
                        <label>Instructor feedback<textarea rows={5} maxLength={10000} value={comment} onChange={(event) => setComment(event.target.value)} /></label>
                        {saveError && <p role="alert">{saveError}</p>}
                        {notice && <p role="status">{notice}</p>}
                        <button disabled={busy || !comment.trim()}>{busy ? 'Sending…' : 'Send feedback'}</button>
                    </form>
                </> : <><h2>Select a submission</h2><p>{selected ? 'This submission is unavailable or you do not have access.' : 'Choose a submitted version to read the code and leave feedback.'}</p></>}
            </section>
        </div>}
    </main>;
}
