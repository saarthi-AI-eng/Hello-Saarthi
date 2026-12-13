import { useId, useState, type FormEvent } from 'react';
import { api } from '../lib/api';

export type StudentReview = {
    messageId: string;
    status: 'open' | 'corrected' | 'dismissed';
    correction?: string | null;
    sourceReference?: string | null;
};

export default function StudentAnswerReview({ messageId, review, onSaved }: {
    messageId: string;
    review?: StudentReview;
    onSaved: (review: StudentReview) => void;
}) {
    const field = useId();
    const [open, setOpen] = useState(false);
    const [draft, setDraft] = useState('');
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState('');

    async function submit(event: FormEvent) {
        event.preventDefault();
        if (!draft.trim() || saving) return;
        setSaving(true);
        setError('');
        try {
            const saved = await api.post<StudentReview>('/reviews/requests', { messageId: Number(messageId), concern: draft.trim() });
            onSaved(saved);
            setOpen(false);
        } catch (failure) {
            setError(failure instanceof Error ? failure.message : 'Could not submit your review request.');
        } finally {
            setSaving(false);
        }
    }

    if (review) return <div className="chat-answer-review" role="status">
        <strong>{review.status === 'corrected' ? 'Instructor correction' : review.status === 'dismissed' ? 'Review closed' : 'Review requested'}</strong>
        {review.correction && <p>{review.correction}</p>}
        {review.sourceReference && <p>Source: {review.sourceReference}</p>}
    </div>;

    return <div className="chat-answer-review">
        <button type="button" className="btn btn-outline btn-sm" aria-expanded={open} onClick={() => setOpen(!open)}>Request instructor review</button>
        {open && <form onSubmit={(event) => void submit(event)}>
            <label htmlFor={field}>What should your instructor check?</label>
            <textarea id={field} className="input" rows={3} maxLength={2000} value={draft}
                onChange={(event) => setDraft(event.target.value)} required disabled={saving} />
            {error && <p role="alert">{error}</p>}
            <button type="submit" className="btn btn-primary btn-sm" disabled={saving || !draft.trim()}>{saving ? 'Sending…' : 'Send review request'}</button>
        </form>}
    </div>;
}
