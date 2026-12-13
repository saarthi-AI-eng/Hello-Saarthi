import { useEffect, useState } from 'react';
import { MessageSquare, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import { formatStreamTimestamp } from '../lib/stream';
import { useAuthStore } from '../stores/auth.store';
import { useToast } from './Toast';

interface Comment {
    id: string;
    userId: string;
    author: string;
    body: string;
    createdAt: string;
}

type Props = ({ courseId: string; itemId: string; videoId?: never } | { videoId: string; courseId?: never; itemId?: never }) & {
    /** Teachers/admins can remove anyone's comment. */
    canModerate: boolean;
};

/** Class comments under one stream post. Loaded when first opened. */
export default function StreamComments({ courseId, itemId, videoId, canModerate }: Props) {
    const userId = useAuthStore((s) => s.user?.id);
    const { showToast } = useToast();
    const [comments, setComments] = useState<Comment[] | null>(null);
    const [open, setOpen] = useState(!!videoId);
    const [text, setText] = useState('');
    const [busy, setBusy] = useState(false);
    const [loadError, setLoadError] = useState('');
    const [retry, setRetry] = useState(0);
    const base = videoId ? `/videos/${videoId}/comments` : `/courses/${courseId}/stream/${itemId}/comments`;
    const hasComments = comments !== null;

    useEffect(() => {
        if (!open || hasComments) return;
        let active = true;
        api.get<Comment[]>(base).then((rows) => { if (active) { setComments(rows); setLoadError(''); } })
            .catch(() => { if (active) setLoadError('Could not load comments.'); });
        return () => { active = false; };
    }, [base, hasComments, open, retry]);

    const send = async () => {
        if (!text.trim()) return;
        setBusy(true);
        try {
            const c = await api.post<Comment>(base, { body: text.trim() });
            setComments((prev) => [...(prev ?? []), c]);
            setText('');
        } catch (e) {
            showToast(e instanceof Error ? e.message : 'Failed to post comment', 'error');
        } finally {
            setBusy(false);
        }
    };

    const remove = async (id: string) => {
        try {
            await api.delete(`${base}/${id}`);
            setComments((prev) => (prev ?? []).filter((c) => c.id !== id));
        } catch (e) {
            showToast(e instanceof Error ? e.message : 'Failed to delete comment', 'error');
        }
    };

    return (
        <div style={{ width: '100%' }}>
            {!videoId && <button type="button" className="btn btn-ghost btn-sm" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
                <MessageSquare size={14} /> {open ? 'Hide class comments' : `Class comments${comments ? ` (${comments.length})` : ''}`}
            </button>}
            {open && (
                <div style={{ marginTop: '0.75rem', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                    {loadError ? <div><p role="alert">{loadError}</p><button type="button" className="btn btn-outline" onClick={() => { setLoadError(''); setRetry((count) => count + 1); }}>Try again</button></div>
                        : !comments ? <p role="status">Loading comments…</p> : videoId && !comments.length && <p>No comments yet.</p>}
                    {(comments ?? []).map((c) => {
                        const timestamp = formatStreamTimestamp(c.createdAt);
                        return (
                            <div key={c.id} style={{ display: 'flex', justifyContent: 'space-between', gap: '0.5rem', fontSize: '0.875rem' }}>
                                <div>
                                    <strong>{c.author}</strong>{' '}
                                    {timestamp && <time dateTime={timestamp.dateTime} style={{ color: 'var(--text-muted)', fontSize: '0.75rem' }}>{timestamp.label}</time>}
                                    <div>{c.body}</div>
                                </div>
                                {(canModerate || c.userId === userId) && (
                                    <button className="btn-icon" aria-label="Delete comment" onClick={() => remove(c.id)}><Trash2 size={14} /></button>
                                )}
                            </div>
                        );
                    })}
                    <form style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }} onSubmit={(e) => { e.preventDefault(); void send(); }}>
                        <input className="input" style={{ flex: '1 1 12rem', minWidth: 0 }} aria-label={videoId ? 'Video discussion comment' : 'Class comment'} placeholder="Add class comment…" value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} />
                        <button className="btn btn-primary btn-sm" type="submit" disabled={busy || !text.trim() || !hasComments}>Post</button>
                    </form>
                </div>
            )}
        </div>
    );
}
