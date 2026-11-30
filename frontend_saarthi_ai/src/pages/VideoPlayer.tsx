import { useState, useRef, useEffect } from 'react';
import { Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Play, Pause, RotateCcw, Volume2, Settings, Maximize, MessageCircle, FileText, CheckCircle2, ChevronRight, Clock, Plus } from 'lucide-react';
import { api, type VideoResponse, type VideoNoteResponse } from '../lib/api';
import { useResourceActivity } from '../lib/useResourceActivity';
import { useAuthStore } from '../stores/auth.store';
import VideoEmbed from '../components/VideoEmbed';
import './VideoPlayer.css';

interface Chapter {
    time: number;
    title: string;
}

function parseChapters(chaptersJson?: string | null): Chapter[] {
    if (!chaptersJson || !chaptersJson.trim()) return [];
    try {
        const raw = JSON.parse(chaptersJson) as unknown;
        if (!Array.isArray(raw)) return [];
        return raw.map((item: unknown) => {
            const o = item as Record<string, unknown>;
            const time = typeof o.time === 'number' ? o.time : Number(o.time) || 0;
            const title = typeof o.title === 'string' ? o.title : String(o.title || '');
            return { time, title };
        }).filter((c) => c.title || c.time >= 0);
    } catch {
        return [];
    }
}

export default function VideoPlayerPage() {
    const { id, courseId } = useParams<{ id: string; courseId: string }>();
    const navigate = useNavigate();
    const [searchParams] = useSearchParams();
    const timestamp = searchParams.get('t');
    const start = Number(timestamp);
    const startSeconds = timestamp && Number.isSafeInteger(start) && start >= 0 ? start : null;
    const videoRef = useRef<HTMLVideoElement>(null);
    const embedPlaying = useRef(false);
    const savedCompletion = useRef<string | null>(null);
    const isStudent = useAuthStore((state) => state.user?.role === 'student');

    const [result, setResult] = useState<{ id: string; video?: VideoResponse; error?: string } | null>(null);
    const [notes, setNotes] = useState<VideoNoteResponse[]>([]);
    const [newNote, setNewNote] = useState('');
    const [noteTimeSeconds, setNoteTimeSeconds] = useState(0);

    const [playing, setPlaying] = useState(false);
    const [currentTime, setCurrentTime] = useState(0);
    const [volume, setVolume] = useState(1);
    const [activeTab, setActiveTab] = useState<'notes' | 'discussion'>('notes');

    const current = result?.id === id ? result : null;
    const video = current?.video && (!courseId || current.video.courseId === courseId) ? current.video : null;
    const loading = Boolean(id && !current);
    const error = id ? current?.error : 'Invalid video';
    const parentCourse = courseId ?? video?.courseId;
    const fromStream = searchParams.get('from') === 'stream';
    const backPath = parentCourse
        ? `/courses/${parentCourse}${fromStream ? '' : '?tab=classwork'}`
        : isStudent ? '/courses' : '/videos';
    const backLabel = parentCourse ? (fromStream ? 'Back to Stream' : 'Back to Classwork') : isStudent ? 'Back to My Courses' : 'Back to Library';
    const isEmbed = Boolean(video?.embedUrl);
    const chapters: Chapter[] = video ? parseChapters(video.chaptersJson) : [];
    const duration = video?.durationSeconds ?? 0;
    useResourceActivity('video', !loading && video?.id === id ? id : undefined, () => {
        if (isEmbed) return embedPlaying.current;
        const player = videoRef.current;
        return Boolean(player && !player.paused && !player.ended && !player.seeking && player.readyState >= 3);
    });

    const saveCompletion = (positionSeconds: number) => {
        if (!isStudent || !id || video?.id !== id || savedCompletion.current === id) return;
        savedCompletion.current = id;
        void api.put(`/videos/${id}/progress`, { positionSeconds: Math.max(0, Math.floor(positionSeconds)), completed: true })
            .catch(() => { if (savedCompletion.current === id) savedCompletion.current = null; });
    };

    useEffect(() => {
        if (!id) return;
        let cancelled = false;
        api.get<VideoResponse>(`/videos/${id}`)
            .then((video) => {
                if (!cancelled) setResult({ id, video });
            })
            .catch((e) => {
                if (!cancelled) setResult({ id, error: e instanceof Error ? e.message : 'Video not found' });
            });
        return () => { cancelled = true; };
    }, [id]);

    useEffect(() => {
        if (!id || !video) return;
        let cancelled = false;
        api.get<VideoNoteResponse[]>(`/videos/${id}/notes`)
            .then((list) => { if (!cancelled) setNotes(list || []); })
            .catch(() => { if (!cancelled) setNotes([]); });
        return () => { cancelled = true; };
    }, [id, video]);

    const togglePlay = () => {
        const player = videoRef.current;
        if (!player) return;
        if (player.paused) void player.play().catch(() => {});
        else player.pause();
    };

    const handleTimeUpdate = () => {
        if (videoRef.current) {
            setCurrentTime(videoRef.current.currentTime);
            setNoteTimeSeconds(Math.floor(videoRef.current.currentTime));
        }
    };

    const formatTime = (seconds: number) => {
        const mins = Math.floor(seconds / 60);
        const secs = Math.floor(seconds % 60);
        return `${mins}:${secs.toString().padStart(2, '0')}`;
    };

    const seekTo = (time: number) => {
        if (videoRef.current) {
            videoRef.current.currentTime = time;
            setCurrentTime(time);
            setNoteTimeSeconds(Math.floor(time));
        }
    };

    const addNote = async () => {
        if (!newNote.trim() || !id) return;
        const timeSeconds = isEmbed ? noteTimeSeconds : Math.floor(currentTime);
        try {
            const created = await api.post<VideoNoteResponse>(`/videos/${id}/notes`, {
                timeSeconds,
                text: newNote.trim(),
            });
            setNotes((prev) => [...prev, created].sort((a, b) => a.timeSeconds - b.timeSeconds));
            setNewNote('');
        } catch {
            // ignore
        }
    };

    if (loading) {
        return (
            <div className="video-player-page">
                <div className="video-loading-state">Loading video…</div>
            </div>
        );
    }
    if (isStudent && !courseId && video?.courseId) {
        return <Navigate to={`/courses/${video.courseId}/videos/${video.id}${searchParams.size ? '?' + searchParams.toString() : ''}`} replace />;
    }
    if (error || !video) {
        return (
            <div className="video-player-page">
                <div className="video-error-state">
                    <p>{error || 'Video not found'}</p>
                    <button type="button" className="btn btn-primary" onClick={() => navigate(backPath)}>
                        ← {backLabel}
                    </button>
                </div>
            </div>
        );
    }

    return (
        <div className="video-player-page">
            <div className="video-main-area">
                <div className="video-header">
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => navigate(backPath)}>
                        ← {backLabel}
                    </button>
                    <h1>{video.title}</h1>
                </div>

                <div className="video-container">
                    {isEmbed ? (
                        <VideoEmbed
                            src={video.embedUrl!}
                            title={video.title}
                            startSeconds={startSeconds}
                            onPlayback={(active, completedAt) => {
                                embedPlaying.current = active;
                                if (completedAt !== undefined) saveCompletion(completedAt);
                            }}
                        />
                    ) : (
                        <>
                            <video
                                key={`${video.id}:${startSeconds ?? ''}`}
                                ref={videoRef}
                                src={video.url}
                                className="video-element"
                                onLoadedMetadata={() => { if (startSeconds !== null) seekTo(startSeconds); }}
                                onTimeUpdate={handleTimeUpdate}
                                onClick={togglePlay}
                                onPlaying={() => setPlaying(true)}
                                onPause={() => setPlaying(false)}
                                onEnded={(event) => {
                                    setPlaying(false);
                                    saveCompletion(event.currentTarget.currentTime);
                                }}
                            />
                            <div className="video-controls-overlay">
                                <div className="video-progress-container" onClick={(e) => {
                                    const rect = e.currentTarget.getBoundingClientRect();
                                    const pos = (e.clientX - rect.left) / rect.width;
                                    seekTo(pos * duration);
                                }}>
                                    <div className="video-progress-bg">
                                        <div className="video-progress-fill" style={{ width: `${duration ? (currentTime / duration) * 100 : 0}%` }} />
                                    </div>
                                    {chapters.map((chap, i) => (
                                        <div key={i} className="chapter-marker" style={{ left: `${duration ? (chap.time / duration) * 100 : 0}%` }} title={chap.title} />
                                    ))}
                                </div>
                                <div className="video-controls-row">
                                    <div className="controls-left">
                                        <button type="button" onClick={togglePlay} className="control-btn">
                                            {playing ? <Pause size={20} /> : <Play size={20} />}
                                        </button>
                                        <button type="button" className="control-btn" onClick={() => seekTo(currentTime - 10)}>
                                            <RotateCcw size={18} />
                                        </button>
                                        <div className="volume-control">
                                            <Volume2 size={18} />
                                            <input
                                                type="range"
                                                min={0}
                                                max={1}
                                                step={0.1}
                                                value={volume}
                                                onChange={(e) => {
                                                    const v = parseFloat(e.target.value);
                                                    setVolume(v);
                                                    if (videoRef.current) videoRef.current.volume = v;
                                                }}
                                                className="volume-slider"
                                            />
                                        </div>
                                        <span className="time-display">
                                            {formatTime(currentTime)} / {formatTime(duration)}
                                        </span>
                                    </div>
                                    <div className="controls-right">
                                        <button type="button" className="control-btn"><Settings size={18} /></button>
                                        <button type="button" className="control-btn"><Maximize size={18} /></button>
                                    </div>
                                </div>
                            </div>
                        </>
                    )}
                </div>

                <div className="video-content-tabs">
                    <div className="tabs-header">
                        <button type="button" className={`tab-btn ${activeTab === 'notes' ? 'active' : ''}`} onClick={() => setActiveTab('notes')}>
                            <FileText size={16} /> My Notes
                        </button>
                        <button type="button" className={`tab-btn ${activeTab === 'discussion' ? 'active' : ''}`} onClick={() => setActiveTab('discussion')}>
                            <MessageCircle size={16} /> Discussion
                        </button>
                    </div>
                    <div className="tab-content">
                        {activeTab === 'notes' && (
                            <div className="notes-section">
                                <div className="add-note-box">
                                    {isEmbed && (
                                        <input
                                            type="number"
                                            min={0}
                                            value={noteTimeSeconds}
                                            onChange={(e) => setNoteTimeSeconds(parseInt(e.target.value, 10) || 0)}
                                            className="input input-sm"
                                            placeholder="Time (sec)"
                                            style={{ width: 80 }}
                                        />
                                    )}
                                    <span className="timestamp-badge"><Clock size={12} /> {formatTime(isEmbed ? noteTimeSeconds : currentTime)}</span>
                                    <input
                                        type="text"
                                        placeholder="Add a timestamped note..."
                                        value={newNote}
                                        onChange={(e) => setNewNote(e.target.value)}
                                        onKeyDown={(e) => e.key === 'Enter' && addNote()}
                                        className="input"
                                    />
                                    <button type="button" className="btn btn-primary btn-sm" onClick={addNote}>
                                        <Plus size={14} /> Add
                                    </button>
                                </div>
                                <div className="notes-list">
                                    {notes.map((note) => (
                                        <div key={note.id} className="note-item" onClick={() => !isEmbed && seekTo(note.timeSeconds)}>
                                            <span className="note-time">{formatTime(note.timeSeconds)}</span>
                                            <p className="note-text">{note.text}</p>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}
                        {activeTab === 'discussion' && (
                            <div className="discussion-placeholder">
                                <p>Join the conversation with other students…</p>
                            </div>
                        )}
                    </div>
                </div>
            </div>

            <div className="video-sidebar">
                <div className="sidebar-header">
                    <h3>Course Content</h3>
                </div>
                <div className="chapters-list">
                    {chapters.length > 0 ? (
                        chapters.map((chap, i) => {
                            const isActive = currentTime >= chap.time && (i === chapters.length - 1 || currentTime < chapters[i + 1].time);
                            return (
                                <button
                                    key={i}
                                    type="button"
                                    className={`chapter-item ${isActive ? 'active' : ''}`}
                                    onClick={() => seekTo(chap.time)}
                                >
                                    <div className="chapter-status">
                                        {!isEmbed && currentTime > chap.time + 30 ? <CheckCircle2 size={16} className="text-success" /> : <div className="chapter-dot" />}
                                    </div>
                                    <div className="chapter-info">
                                        <span className="chapter-title">{chap.title}</span>
                                        <span className="chapter-time">{formatTime(chap.time)}</span>
                                    </div>
                                    {isActive && <ChevronRight size={16} className="chapter-active-icon" />}
                                </button>
                            );
                        })
                    ) : (
                        <p className="video-sidebar-empty">No chapters. Duration: {formatTime(duration)}</p>
                    )}
                </div>
            </div>
        </div>
    );
}
