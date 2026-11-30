import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { ChevronLeft, ChevronRight, Layers, Plus, X } from 'lucide-react';
import { api } from '../lib/api';
import './FlashcardsDialog.css';

export type FlashcardSource = { text: string; topic: string; courseTitle?: string };

type Flashcard = {
    id: string;
    topic: string;
    front: string;
    back: string;
    difficulty: 'easy' | 'medium' | 'hard';
    nextReviewAt: string | null;
};

const reviewDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
const ratings = [
    { label: 'Again', quality: 1 },
    { label: 'Hard', quality: 3 },
    { label: 'Good', quality: 4 },
    { label: 'Easy', quality: 5 },
] as const;

function isDue(card: Flashcard) {
    return !card.nextReviewAt || Date.parse(card.nextReviewAt) <= Date.now();
}

function errorMessage(error: unknown, fallback: string) {
    return error instanceof Error ? error.message : fallback;
}

function mergeCards(library: Flashcard[], updates: Flashcard[]) {
    const merged = new Map(library.map((card) => [card.id, card]));
    for (const card of updates) merged.set(card.id, card);
    return [...merged.values()];
}

export default function FlashcardsDialog({ source, onClose }: { source?: FlashcardSource; onClose: () => void }) {
    const id = useId();
    const dialog = useRef<HTMLDialogElement>(null);
    const cardSummary = useRef<HTMLHeadingElement>(null);
    const dueTab = useRef<HTMLButtonElement>(null);
    const moveFocusAfterReview = useRef(false);
    const [cards, setCards] = useState<Flashcard[] | null>(null);
    const [loadError, setLoadError] = useState('');
    const [retry, setRetry] = useState(0);
    const [view, setView] = useState<'library' | 'create'>(source ? 'create' : 'library');
    const [scope, setScope] = useState<'due' | 'all'>('due');
    const [topic, setTopic] = useState('');
    const [selectedId, setSelectedId] = useState<string>();
    const [revealedId, setRevealedId] = useState<string>();
    const [draftText, setDraftText] = useState(source?.text.slice(0, 6000) ?? '');
    const [draftTopic, setDraftTopic] = useState(source?.topic.slice(0, 255) ?? '');
    const [busy, setBusy] = useState(false);
    const [actionError, setActionError] = useState('');
    const [feedback, setFeedback] = useState('');

    const topics = [...new Set((cards ?? []).map((card) => card.topic))];
    const filtered = (cards ?? []).filter((card) => !topic || card.topic === topic);
    const due = filtered.filter(isDue);
    const visible = scope === 'due' ? due : filtered;
    const selectedIndex = visible.findIndex((card) => card.id === selectedId);
    const index = Math.max(0, selectedIndex);
    const active = visible[index];
    const revealed = active && active.id === revealedId;

    useEffect(() => {
        const panel = dialog.current;
        if (!panel) return;
        const trigger = document.activeElement;
        panel.showModal();
        return () => {
            panel.close();
            if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
        };
    }, []);

    useEffect(() => {
        let cancelled = false;
        api.get<{ cards: Flashcard[] }>('/chat/flashcards')
            .then(({ cards }) => {
                if (!cancelled) setCards((previous) => mergeCards(cards, previous ?? []));
            })
            .catch((error: unknown) => { if (!cancelled) setLoadError(errorMessage(error, 'Could not load flashcards.')); });
        return () => { cancelled = true; };
    }, [retry]);

    useLayoutEffect(() => {
        if (!moveFocusAfterReview.current || busy) return;
        moveFocusAfterReview.current = false;
        (cardSummary.current ?? dueTab.current)?.focus();
    }, [busy]);

    function changeCard(id?: string) {
        setSelectedId(id);
        setRevealedId(undefined);
        setActionError('');
        setFeedback('');
    }

    function changeView(next: 'library' | 'create') {
        setView(next);
        setActionError('');
        setFeedback('');
    }

    async function generate(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (busy || draftText.trim().length < 10 || !draftTopic.trim()) return;
        setBusy(true);
        setActionError('');
        try {
            const result = await api.post<{ cards: Flashcard[] }>('/chat/flashcards/generate', {
                topic: draftTopic.trim(), sourceText: draftText.trim(), courseTitle: source?.courseTitle, maxCards: 6,
            });
            if (!result.cards.length) {
                setActionError('No cards were generated. Add a few more details to your study text and try again.');
                return;
            }
            const saved = result.cards;
            setCards((previous) => mergeCards(previous ?? [], saved));
            if (loadError) {
                setLoadError('');
                setRetry((count) => count + 1);
            }
            setView('library');
            setScope('all');
            setTopic('');
            changeCard(saved[0].id);
            setFeedback(`${saved.length} ${saved.length === 1 ? 'card is' : 'cards are'} ready to study.`);
            moveFocusAfterReview.current = true;
        } catch (error) {
            setActionError(errorMessage(error, 'Could not create flashcards.'));
        } finally {
            setBusy(false);
        }
    }

    async function review(card: Flashcard, quality: number) {
        if (busy) return;
        setBusy(true);
        setActionError('');
        try {
            const result = await api.post<{ nextReviewAt: string }>('/chat/flashcards/review', { cardId: card.id, quality });
            setCards((previous) => previous?.map((item) => item.id === card.id ? { ...item, nextReviewAt: result.nextReviewAt } : item) ?? []);
            changeCard(visible[(index + 1) % visible.length]?.id);
            setFeedback(`Review saved. Next review ${reviewDate.format(new Date(result.nextReviewAt))}.`);
            moveFocusAfterReview.current = true;
        } catch (error) {
            setActionError(errorMessage(error, 'Could not save your review. Try again.'));
        } finally {
            setBusy(false);
        }
    }

    return <dialog ref={dialog} className="flashcards-dialog" aria-labelledby={`${id}-title`}
        onCancel={(event) => { event.preventDefault(); onClose(); }}>
        <header className="flashcards-header">
            <div className="flashcards-header-mark"><Layers size={21} aria-hidden="true" /></div>
            <div>
                <h2 id={`${id}-title`}>Flashcards</h2>
                <p>{view === 'create' ? 'Create cards from a tutor answer or study notes.' : 'Practice recall and come back when cards are due.'}</p>
            </div>
            <button type="button" className="btn btn-ghost btn-sm flashcards-close" onClick={onClose} aria-label="Close flashcards"><X size={20} /></button>
        </header>
        <div className="flashcards-workspace">
            {view === 'create' ? <form className="flashcards-form" onSubmit={(event) => void generate(event)}>
                <label htmlFor={`${id}-topic`}>Card topic</label>
                <input id={`${id}-topic`} className="input" value={draftTopic} onChange={(event) => setDraftTopic(event.target.value)} maxLength={255}
                    placeholder="e.g. Sampling and aliasing" required disabled={busy} />
                <label htmlFor={`${id}-text`}>Study text</label>
                <textarea id={`${id}-text`} className="input" value={draftText} onChange={(event) => setDraftText(event.target.value)}
                    minLength={10} maxLength={6000} required rows={6} disabled={busy} />
                {actionError && <p className="flashcards-error" role="alert">{actionError}</p>}
                <div className="flashcards-form-actions">
                    <button type="button" className="btn btn-secondary" onClick={() => changeView('library')} disabled={busy}>Back to cards</button>
                    <button type="submit" className="btn btn-primary" disabled={busy || !draftTopic.trim() || draftText.trim().length < 10}>
                        {busy ? 'Creating cards…' : 'Generate flashcards'}
                    </button>
                </div>
            </form> : <>
                <div className="flashcards-tools">
                    <div className="flashcards-scopes" aria-label="Review selection" role="group">
                        <button ref={dueTab} type="button" aria-pressed={scope === 'due'} disabled={busy}
                            onClick={() => { setScope('due'); changeCard(); }}>Due <span>{due.length}</span></button>
                        <button type="button" aria-pressed={scope === 'all'} disabled={busy}
                            onClick={() => { setScope('all'); changeCard(); }}>All cards <span>{filtered.length}</span></button>
                    </div>
                    <button type="button" className="btn btn-outline btn-sm" onClick={() => changeView('create')} disabled={busy || !cards}>
                        <Plus size={16} aria-hidden="true" /> Create cards
                    </button>
                </div>
                {topics.length > 1 && <div className="flashcards-filter">
                    <label htmlFor={`${id}-filter`}>Topic</label>
                    <select id={`${id}-filter`} className="input" value={topic} disabled={busy} onChange={(event) => { setTopic(event.target.value); changeCard(); }}>
                        <option value="">All topics</option>
                        {topics.map((name) => <option key={name} value={name}>{name}</option>)}
                    </select>
                </div>}
                {loadError ? <div className="flashcards-empty">
                    <p role="alert">{loadError}</p>
                    <button className="btn btn-secondary" type="button" onClick={() => { setLoadError(''); setRetry((count) => count + 1); }}>Try again</button>
                </div> : !cards ? <p className="flashcards-empty" role="status">Loading flashcards…</p> : active ? <>
                    <section className="flashcard-face" aria-labelledby={`${id}-question`}>
                        <div className="flashcard-meta">
                            <span>{active.topic}</span><span className="flashcard-position">Card {index + 1} of {visible.length}</span>
                        </div>
                        <h3 ref={cardSummary} id={`${id}-question`} tabIndex={-1}>{active.front}</h3>
                        {revealed && <div className="flashcard-answer" id={`${id}-answer`}>
                            <span>Answer</span><p>{active.back}</p>
                        </div>}
                        {!isDue(active) && active.nextReviewAt && <p className="flashcard-next">Next review {reviewDate.format(new Date(active.nextReviewAt))}</p>}
                    </section>
                    <div className="flashcard-navigation">
                        <button className="btn btn-ghost btn-sm" type="button" aria-label="Previous card" disabled={busy || index === 0}
                            onClick={() => changeCard(visible[index - 1].id)}><ChevronLeft size={19} aria-hidden="true" /></button>
                        <button className="btn btn-primary" type="button" aria-expanded={Boolean(revealed)} disabled={busy}
                            aria-controls={revealed ? `${id}-answer` : undefined}
                            onClick={() => setRevealedId(revealed ? undefined : active.id)}>{revealed ? 'Hide answer' : 'Reveal answer'}</button>
                        <button className="btn btn-ghost btn-sm" type="button" aria-label="Next card" disabled={busy || index >= visible.length - 1}
                            onClick={() => changeCard(visible[index + 1].id)}><ChevronRight size={19} aria-hidden="true" /></button>
                    </div>
                    {revealed && isDue(active) && <fieldset className="flashcard-ratings">
                        <legend>How well did you remember?</legend>
                        {ratings.map(({ label, quality }) => <button key={label} className="btn btn-outline btn-sm" type="button"
                            disabled={busy} onClick={() => void review(active, quality)}>{label}</button>)}
                    </fieldset>}
                </> : <div className="flashcards-empty">
                    <h3>{cards.length ? 'You’re caught up' : 'No flashcards yet'}</h3>
                    <p>{cards.length ? 'Use All cards to browse upcoming reviews.' : 'Create cards from study notes or a saved tutor answer.'}</p>
                </div>}
                {actionError && <p className="flashcards-error" role="alert">{actionError}</p>}
                {feedback && <p className="flashcards-feedback" role="status">{feedback}</p>}
            </>}
        </div>
    </dialog>;
}
