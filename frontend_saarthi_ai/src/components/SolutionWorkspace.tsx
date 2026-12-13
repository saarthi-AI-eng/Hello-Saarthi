import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api, getAllPages, type CourseResponse } from '../lib/api';
import './AnswerReview.css';

export type SavedSolution = {
  id: number;
  course: number;
  created: string;
  data: {
    title: string;
    language: string;
    code: string;
    status: string;
    feedback: { comment: string; at: string }[];
  };
};

export default function SolutionWorkspace({ code, language, onLoad }: {
  code: string;
  language: string;
  onLoad: (solution: SavedSolution) => void;
}) {
  const [params] = useSearchParams();
  const requestedCourse = params.get('course');
  const linkedId = Number(params.get('solution'));
  const [courses, setCourses] = useState<CourseResponse[] | null>(null);
  const [selectedCourse, setSelectedCourse] = useState<string | null>(null);
  const [title, setTitle] = useState('Filter design');
  const [rows, setRows] = useState<SavedSolution[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [courseError, setCourseError] = useState(false);
  const [versionsError, setVersionsError] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const loadVersions = useCallback(async () => {
    try {
      setRows(await api.get<SavedSolution[]>('/product/solutions'));
      setVersionsError(false);
    } catch {
      setVersionsError(true);
    }
  }, []);

  useEffect(() => {
    void loadVersions();
    getAllPages<CourseResponse>('/courses')
      .then(setCourses)
      .catch(() => setCourseError(true));
  }, [loadVersions]);

  const linked = rows?.find(row => row.id === linkedId);
  const contextCourse = requestedCourse || (linked ? String(linked.course) : '');
  const defaultCourse = courses?.some(course => String(course.id) === contextCourse)
    ? contextCourse : courses?.length === 1 ? String(courses[0].id) : '';
  const course = selectedCourse ?? defaultCourse;
  const reason = courseError ? 'Could not load your courses. Refresh before saving or submitting.'
    : !courses ? 'Loading your courses…'
    : !course ? courses.length ? 'Choose a course to save or submit.' : 'Join a course before saving or submitting work.'
      : !title.trim() ? 'Enter a solution title.'
        : !code.trim() ? 'Enter code in the editor.' : '';

  async function save(status: 'draft' | 'submitted') {
    if (busy || reason) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api.post<{ id: number }>('/product/solutions', {
        courseId: Number(course), title: title.trim(), code, language, status,
      });
      setNotice(status === 'submitted'
        ? 'Submitted version #' + result.id + ' to your instructor.'
        : 'Saved version #' + result.id + '. Open it later under Saved versions.');
      await loadVersions();
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not save this version.');
    } finally {
      setBusy(false);
    }
  }

  function loadVersion(solution: SavedSolution) {
    setSelectedCourse(courses ? (courses.some(item => Number(item.id) === solution.course) ? String(solution.course) : '') : null);
    setTitle(solution.data.title);
    onLoad(solution);
    setNotice('Loaded version #' + solution.id + ' into the editor.');
  }

  return (
    <section className="answer-review solution-workspace" aria-labelledby="saved-work-title">
      <h2 id="saved-work-title">Saved work & submissions</h2>
      <p>Save a draft to keep working, or submit a version for instructor feedback.</p>
      {linked && <section className="review-correction" aria-label="Feedback for linked submission">
        <h3>{linked.data.title}</h3>
        {linked.data.feedback.length ? linked.data.feedback.map((item, index) =>
          <blockquote key={index}>{item.comment}</blockquote>) : <p>Awaiting instructor feedback.</p>}
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => loadVersion(linked)}>Load submitted code</button>
      </section>}
      {linkedId > 0 && rows && !versionsError && !linked && <p>This saved version is unavailable to this account.</p>}
      <label>Course<select value={course} onChange={event => setSelectedCourse(event.target.value)}>
        <option value="">Choose course</option>
        {courses?.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select></label>
      <label>Solution title<input maxLength={200} value={title} onChange={event => setTitle(event.target.value)} /></label>
      <div className="review-actions">
        <button type="button" className="btn btn-secondary" disabled={busy || Boolean(reason)} onClick={() => void save('draft')}>Save version</button>
        <button type="button" className="btn btn-primary" disabled={busy || Boolean(reason)} onClick={() => void save('submitted')}>Submit to instructor</button>
      </div>
      {reason && <p role={courseError ? 'alert' : undefined}>{reason}</p>}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      <details>
        <summary>{rows && !versionsError ? `Saved versions (${rows.length})` : 'Saved versions'}</summary>
        {!rows && !versionsError && <p role="status">Loading saved versions…</p>}
        {versionsError && <div>
          <p role="alert">Could not load the latest saved versions.</p>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadVersions()}>Retry loading saved versions</button>
        </div>}
        {rows?.length === 0 && !versionsError && <p>No saved solutions yet.</p>}
        {rows?.map(row => (
          <article key={row.id}>
            <strong>{row.data.title}</strong>
            <p>Version #{row.id} · {row.data.language} · {row.data.status} · {new Date(row.created).toLocaleString()}</p>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => loadVersion(row)}>Load version</button>
            {row.data.feedback.map((item, index) => (
              <blockquote className="review-correction" key={index}>{item.comment} <small>· {new Date(item.at).toLocaleDateString()}</small></blockquote>
            ))}
          </article>
        ))}
      </details>
    </section>
  );
}
