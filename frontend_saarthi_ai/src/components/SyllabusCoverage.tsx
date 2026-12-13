import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, BookOpen, ChartNoAxesCombined, Check, ExternalLink, FilePenLine } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import ConfirmModal from './ConfirmModal';
import SyllabusEditor from './SyllabusEditor';
import { api } from '../lib/api';
import { activityKey, activityLabels, type CourseActivity, type Coverage, type SyllabusActivity,
    type SyllabusReport, type SyllabusView, type UnitDraft } from '../lib/syllabus';
import './CourseSyllabus.css';

function progressLabel(coverage: Coverage) {
    return coverage.required ? `${coverage.completed} of ${coverage.required} required activities complete` : 'No required activities';
}

function Progress({ coverage }: { coverage: Coverage }) {
    return <div className="syllabus-progress">
        <span>{progressLabel(coverage)}</span>
        {coverage.percent !== null && <progress aria-label={progressLabel(coverage)} max={coverage.required} value={coverage.completed} />}
    </div>;
}

function ActivityLink({ item, primary = false }: { item: CourseActivity; primary?: boolean }) {
    if (!item.href) return null;
    const className = primary ? 'btn btn-primary' : 'syllabus-title-link';
    const label = primary ? `Open ${activityLabels[item.kind].toLowerCase()}` : item.title;
    return item.external
        ? <a className={className} href={item.href} target="_blank" rel="noopener noreferrer" aria-label={`${label} (opens in a new tab)`}>{label} <ExternalLink size={15} /></a>
        : <Link className={className} to={item.href}>{label}{primary && <ArrowRight size={16} />}</Link>;
}

function LearningPath({ data, preview, pending, onComplete }: {
    data: SyllabusView; preview: boolean; pending?: string; onComplete?: (item: SyllabusActivity) => void;
}) {
    const next = data.nextActivity;
    if (!data.units.length) return <div className="syllabus-empty">
        <h3>No syllabus units yet</h3><p>{preview ? 'Add units in the editor to preview the learning path.' : 'Your instructor is still setting up the syllabus. You can find available activities in Classwork.'}</p>
    </div>;
    return <>
        {preview && <p className="syllabus-preview">Preview of the current draft. Completion controls are available to students.</p>}
        <div className="syllabus-overview">
            <section className="syllabus-summary">
                <h3>Course completion</h3>
                {data.progress.percent !== null && <strong className="syllabus-percent">{data.progress.percent}%</strong>}
                <Progress coverage={data.progress} />
                <p>Required activities count toward completion. Quiz and assignment scores are tracked separately.</p>
            </section>
            {next && <section className="syllabus-next">
                <h3>Next required activity</h3>
                <span className="syllabus-kind">{next.unitTitle} · {activityLabels[next.kind]}</span>
                <strong>{next.title}</strong>
                {next.href ? !preview && <ActivityLink item={next} primary /> : <p className="syllabus-unavailable">This activity is unavailable. Ask your instructor to update the link.</p>}
            </section>}
            {!next && data.progress.required > 0 && <section className="syllabus-next"><h3>All required activities complete</h3><p>You can revisit any activity or try the optional work.</p></section>}
        </div>
        {data.units.map((unit) => <section key={unit.id} className="syllabus-unit" aria-labelledby={`syllabus-unit-title-${unit.id}`}>
            <div className="syllabus-unit-header">
                <div><h3 id={`syllabus-unit-title-${unit.id}`}>{unit.title}</h3>{unit.description && <p>{unit.description}</p>}</div>
                <Progress coverage={unit.progress} />
            </div>
            {!unit.activities.length && <p className="syllabus-unit-empty">No activities have been linked to this unit.</p>}
            <ol className="syllabus-activities">
                {unit.activities.map((item) => <li key={activityKey(item)} className="syllabus-activity">
                    <div className="syllabus-activity-name">
                        <div className="syllabus-labels"><span className="syllabus-kind">{activityLabels[item.kind]}</span><span className={item.required ? 'syllabus-tag' : 'syllabus-tag syllabus-tag-optional'}>{item.required ? 'Required' : 'Optional'}</span></div>
                        {item.href && !preview ? <ActivityLink item={item} /> : <strong>{item.title}</strong>}
                        {!item.href ? <span className="syllabus-unavailable">Unavailable · Your instructor can update this link.</span>
                            : item.complete ? <span className="syllabus-done"><Check size={16} /> {item.completionMethod === 'manual' ? 'Marked complete' : 'Submission recorded'}</span>
                            : item.completionMethod === 'submission' && <span className="syllabus-muted">Completes when submitted</span>}
                    </div>
                    {!preview && item.href && item.completionMethod === 'manual' && <button type="button" className="btn btn-outline" disabled={!!pending}
                        aria-label={`${item.complete ? 'Undo completion for' : 'Mark complete'} ${item.title}`} onClick={() => onComplete?.(item)}>
                        {pending === activityKey(item) ? 'Saving…' : item.complete ? 'Undo completion' : 'Mark complete'}
                    </button>}
                </li>)}
            </ol>
        </section>)}
    </>;
}

function ClassReport({ courseId }: { courseId: string }) {
    const [data, setData] = useState<SyllabusReport>();
    const [error, setError] = useState('');
    const [retry, setRetry] = useState(0);
    useEffect(() => {
        let current = true;
        api.get<SyllabusReport>(`/courses/${courseId}/syllabus/coverage/report`)
            .then((report) => { if (current) setData(report); })
            .catch((reason: unknown) => { if (current) setError(reason instanceof Error ? reason.message : 'Could not load the class report.'); });
        return () => { current = false; };
    }, [courseId, retry]);
    if (error) return <div className="syllabus-message"><p role="alert">{error}</p><button className="btn btn-secondary" onClick={() => { setError(''); setRetry((count) => count + 1); }}>Retry report</button></div>;
    if (!data) return <p role="status">Loading class coverage…</p>;
    return <div className="syllabus-report">
        <section className="syllabus-summary">
            <h3>Class coverage</h3>
            <strong>{data.enrolled} enrolled {data.enrolled === 1 ? 'student' : 'students'}</strong>
            {data.required > 0 && data.enrolled > 0 && <p>{data.fullyComplete} of {data.enrolled} have completed all required activities.</p>}
            {!data.enrolled && <p>No students are enrolled in this course yet.</p>}
            {data.enrolled > 0 && <p>Students with zero recorded completions are included. Completion shows submitted or checked-off work.</p>}
        </section>
        {data.units.length === 0 ? <div className="syllabus-empty">Create a syllabus to see unit coverage here.</div> : <>
            <section className="syllabus-unit syllabus-report-block">
                <h3>Coverage by unit</h3>
                <ul className="syllabus-report-list">{data.units.map((unit) => <li key={unit.id}>
                    <strong>{unit.title}</strong><span>{!unit.required ? 'No required activities' : !data.enrolled ? `${unit.required} required activities` : `${unit.completedStudents} of ${data.enrolled} students complete`}</span>
                </li>)}</ul>
            </section>
            {data.enrolled > 0 && <section className="syllabus-unit syllabus-report-block">
                <h3>Student breakdown</h3>
                {data.students.map((student) => <details className="syllabus-student-row" key={student.id}>
                    <summary><strong>{student.name}</strong><span>{progressLabel(student.progress)}</span></summary>
                    <ul className="syllabus-report-list">{student.units.map((unit) => <li key={unit.id}>
                        <div><strong>{unit.title}</strong>{unit.remaining.length > 0 && <p>Still to do · {unit.remaining.join(', ')}</p>}</div>
                        <span>{progressLabel(unit.progress)}</span>
                    </li>)}</ul>
                </details>)}
            </section>}
        </>}
    </div>;
}

function makeDraft(data: SyllabusView): UnitDraft[] {
    return data.units.map(({ id, title, description, activities }) => ({ id, key: `unit-${id}`, title, description, activities }));
}

function draftPreview(units: UnitDraft[], version: number): SyllabusView {
    const count = (required: number) => ({ required, completed: 0, percent: required ? 0 : null });
    const preview = units.map((unit, index) => ({ ...unit, id: unit.id ?? -(index + 1),
        title: unit.title.trim() || `Unit ${index + 1}`, progress: count(unit.activities.filter((item) => item.required).length) }));
    const next = preview.flatMap((unit) => unit.activities.filter((item) => item.required).map((item) => ({ ...item, unitId: unit.id, unitTitle: unit.title })))[0];
    return { version, units: preview, progress: count(preview.reduce((total, unit) => total + unit.progress.required, 0)), nextActivity: next ?? null };
}

export default function SyllabusCoverage({ courseId, canManage }: { courseId: string; canManage: boolean }) {
    const [params, setParams] = useSearchParams();
    const mode = params.get('view');
    const report = canManage && mode === 'report';
    const preview = canManage && mode === 'preview';
    const [data, setData] = useState<SyllabusView>();
    const [draft, setDraft] = useState<UnitDraft[]>([]);
    const [catalog, setCatalog] = useState<CourseActivity[]>([]);
    const [error, setError] = useState('');
    const [actionError, setActionError] = useState('');
    const [notice, setNotice] = useState('');
    const [saving, setSaving] = useState(false);
    const [pending, setPending] = useState<string>();
    const [confirmReload, setConfirmReload] = useState(false);
    const endpoint = `/courses/${courseId}/syllabus/coverage`;
    const dirty = !!data && canManage && JSON.stringify(draft) !== JSON.stringify(makeDraft(data));

    const load = useCallback(async () => {
        setData(undefined);
        setError('');
        setActionError('');
        setNotice('');
        try {
            const [view, activities] = await Promise.all([api.get<SyllabusView>(endpoint),
                canManage ? api.get<CourseActivity[]>(`${endpoint}/activities`) : Promise.resolve([])]);
            setData(view);
            setDraft(makeDraft(view));
            setCatalog(activities);
        } catch (reason) {
            setError(reason instanceof Error ? reason.message : 'Could not load the syllabus.');
        }
    }, [endpoint, canManage]);

    useEffect(() => { void load(); }, [load]);
    useEffect(() => {
        if (!dirty) return;
        const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
        window.addEventListener('beforeunload', warn);
        return () => window.removeEventListener('beforeunload', warn);
    }, [dirty]);

    function navigateTo(view: string) {
        const next = new URLSearchParams(params);
        if (view) next.set('view', view);
        else next.delete('view');
        setParams(next);
    }

    async function save() {
        if (!data || saving) return;
        setSaving(true);
        setActionError('');
        setNotice('');
        const units = draft.map(({ id, title, description, activities }) => ({ id, title: title.trim(), description: description.trim(),
            activities: activities.map(({ kind, resourceId, required }) => ({ kind, resourceId, required })) }));
        try {
            if (units.some((unit) => !unit.title)) throw new Error('Give every unit a name before saving.');
            const saved = await api.put<SyllabusView>(endpoint, { version: data.version, units });
            setData(saved);
            setDraft(makeDraft(saved));
            setNotice('Syllabus saved. Students can see the updated learning path.');
        } catch (reason) {
            setActionError(reason instanceof Error ? reason.message : 'Could not save the syllabus. Your draft is still here.');
        } finally {
            setSaving(false);
        }
    }

    async function toggleCompletion(item: SyllabusActivity) {
        if (pending) return;
        setPending(activityKey(item));
        setActionError('');
        setNotice('');
        try {
            setData(await api.put<SyllabusView>(`${endpoint}/completion/${item.kind}/${item.resourceId}`, { completed: !item.complete }));
            setNotice(item.complete ? `Completion cleared for ${item.title}.` : `${item.title} marked complete.`);
        } catch (reason) {
            setActionError(reason instanceof Error ? reason.message : 'Could not save completion. Try again.');
        } finally {
            setPending(undefined);
        }
    }

    return <section className="course-syllabus" aria-labelledby="syllabus-heading">
        <header className="syllabus-heading">
            <div><h2 id="syllabus-heading">Syllabus</h2><p>{canManage ? 'Build the course learning path and review class completion.' : 'Follow the course in order and see what to do next.'}</p></div>
            {canManage && <nav className="syllabus-nav" aria-label="Syllabus views">
                <button className="btn btn-outline" aria-pressed={!preview && !report} onClick={() => navigateTo('')}><FilePenLine size={16} /> Edit syllabus</button>
                <button className="btn btn-outline" aria-pressed={preview} onClick={() => navigateTo('preview')}><BookOpen size={16} /> Student preview</button>
                <button className="btn btn-outline" aria-pressed={report} onClick={() => navigateTo('report')}><ChartNoAxesCombined size={16} /> Class report</button>
            </nav>}
        </header>
        {notice && <p className="syllabus-message syllabus-success" role="status">{notice}</p>}
        {actionError && <div className="syllabus-message syllabus-error"><p role="alert">{actionError}</p>
            {canManage && <button className="btn btn-outline" onClick={() => setConfirmReload(true)}>Reload saved syllabus</button>}
        </div>}
        {report ? <ClassReport courseId={courseId} /> : error ? <div className="syllabus-message syllabus-error"><p role="alert">{error}</p><button className="btn btn-outline" onClick={() => void load()}>Retry syllabus</button></div>
            : !data ? <p role="status">Loading syllabus…</p> : canManage && !preview ?
                <SyllabusEditor units={draft} catalog={catalog} saving={saving} dirty={dirty} onChange={setDraft} onSave={() => void save()} /> :
                <LearningPath data={preview ? draftPreview(draft, data.version) : data} preview={preview} pending={pending} onComplete={(item) => void toggleCompletion(item)} />}
        <ConfirmModal open={confirmReload} title="Reload saved syllabus?" message="The saved version will replace your current draft. Copy any unsaved changes you want to keep before reloading."
            confirmLabel="Reload saved syllabus" onCancel={() => setConfirmReload(false)} onConfirm={() => { setConfirmReload(false); void load(); }} />
    </section>;
}
