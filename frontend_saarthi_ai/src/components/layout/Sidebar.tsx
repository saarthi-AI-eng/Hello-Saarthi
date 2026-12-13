import { useState, useRef, useCallback, useEffect } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import {
    LayoutDashboard, BookOpen, MessageSquare, Code2,
    BarChart3, Settings, ChevronLeft, ChevronRight,
    GraduationCap, Eye, Flame, BookMarked, GripVertical, ClipboardCheck, BookOpenCheck
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import './Sidebar.css';
import { LogoIcon } from '../LogoIcon';
import { useAuthStore } from '../../stores/auth.store';
import { api, type ProgressResponse } from '../../lib/api';

interface NavItem {
    path: string;
    label: string;
    icon: LucideIcon;
    badge?: string;
}

const DEFAULT_NAV_ITEMS: NavItem[] = [
    { path: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
    { path: '/courses', label: 'My Courses', icon: BookOpen },
    { path: '/chat', label: 'AI Tutor Chat', icon: MessageSquare, badge: 'AI' },
    { path: '/quiz', label: 'Exam Practice', icon: GraduationCap },
    { path: '/code-lab', label: 'Coding Lab', icon: Code2 },
    { path: '/videos', label: 'Video Library', icon: Eye },
    { path: '/progress', label: 'Analytics', icon: BarChart3 },
    { path: '/study-material', label: 'Study Materials', icon: BookMarked },
    { path: '/ask-notes', label: 'Ask the Notes', icon: BookOpenCheck },
];

const TEACHER_NAV_ITEMS: NavItem[] = [
    { path: '/progress', label: 'Class Analytics', icon: BarChart3 },
    { path: '/courses', label: 'My Courses', icon: BookOpen },
    { path: '/videos', label: 'Video Library', icon: Eye },
    { path: '/code-lab', label: 'Coding Lab', icon: Code2 },
    { path: '/coding-submissions', label: 'Coding submissions', icon: Code2 },
    { path: '/ask-notes', label: 'Ask the Notes', icon: BookOpenCheck },
];

const QA_REVIEWER_NAV_ITEMS: NavItem[] = [
    { path: '/qa-review', label: 'QA Review', icon: ClipboardCheck },
];

const ICON_MAP: Record<string, LucideIcon> = {
    '/dashboard': LayoutDashboard,
    '/courses': BookOpen,
    '/chat': MessageSquare,
    '/quiz': GraduationCap,
    '/code-lab': Code2,
    '/videos': Eye,
    '/progress': BarChart3,
    '/study-material': BookMarked,
    '/ask-notes': BookOpenCheck,
    '/qa-review': ClipboardCheck,
};

const STORAGE_KEY = 'saarthi-sidebar-order';

function loadOrder(defaults: NavItem[], key: string): NavItem[] {
    try {
        const raw = localStorage.getItem(key);
        if (!raw) return defaults;
        const paths: string[] = JSON.parse(raw);
        if (!Array.isArray(paths) || paths.length === 0) return defaults;

        const itemMap = new Map(defaults.map((it) => [it.path, it]));
        const ordered: NavItem[] = [];
        for (const p of paths) {
            const item = itemMap.get(p);
            if (item) {
                ordered.push(item);
                itemMap.delete(p);
            }
        }
        // Append any new items that weren't in stored order
        for (const remaining of itemMap.values()) {
            ordered.push(remaining);
        }
        return ordered;
    } catch {
        return defaults;
    }
}

function saveOrder(items: NavItem[], key: string) {
    try {
        localStorage.setItem(key, JSON.stringify(items.map((i) => i.path)));
    } catch {
        // ignore storage errors
    }
}

const bottomItems = [
    { path: '/settings', label: 'Settings', icon: Settings },
];

export default function Sidebar() {
    const [collapsed, setCollapsed] = useState(false);
    const location = useLocation();
    const role = useAuthStore((s) => s.user?.role);
    const isTeacher = role === 'teacher';
    const isQAReviewer = role === 'qa_reviewer';
    const orderKey = isTeacher ? `${STORAGE_KEY}-teacher` : isQAReviewer ? `${STORAGE_KEY}-qa-reviewer` : STORAGE_KEY;

    // Real streak: consecutive days with a quiz, Code Lab submit or AI Tutor question.
    const [streak, setStreak] = useState<number | null>(null);
    useEffect(() => {
        if (isTeacher || isQAReviewer) return;
        api.get<ProgressResponse>('/users/me/progress')
            .then((p) => setStreak(p.streakDays))
            .catch(() => setStreak(null));
    }, [isTeacher, isQAReviewer, location.pathname]);

    // Draggable nav items
    const [navItems, setNavItems] = useState<NavItem[]>(() =>
        loadOrder(isTeacher ? TEACHER_NAV_ITEMS : isQAReviewer ? QA_REVIEWER_NAV_ITEMS : DEFAULT_NAV_ITEMS, orderKey));
    const dragIdx = useRef<number | null>(null);
    const [dragOverIdx, setDragOverIdx] = useState<number | null>(null);

    // Persist whenever navItems changes
    useEffect(() => {
        saveOrder(navItems, orderKey);
    }, [navItems, orderKey]);

    const handleDragStart = useCallback((idx: number) => {
        dragIdx.current = idx;
    }, []);

    const handleDragOver = useCallback((e: React.DragEvent, idx: number) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        setDragOverIdx(idx);
    }, []);

    const handleDrop = useCallback((e: React.DragEvent, dropIdx: number) => {
        e.preventDefault();
        const fromIdx = dragIdx.current;
        if (fromIdx === null || fromIdx === dropIdx) {
            setDragOverIdx(null);
            return;
        }
        setNavItems((prev) => {
            const next = [...prev];
            const [moved] = next.splice(fromIdx, 1);
            next.splice(dropIdx, 0, moved);
            return next;
        });
        dragIdx.current = null;
        setDragOverIdx(null);
    }, []);

    const handleDragEnd = useCallback(() => {
        dragIdx.current = null;
        setDragOverIdx(null);
    }, []);

    return (
        <aside className={`sidebar ${collapsed ? 'sidebar-collapsed' : ''}`}>
            {/* Brand */}
            <div className="sidebar-brand">
                <div className="sidebar-logo">
                    <LogoIcon size={24} />
                </div>
                {!collapsed && <span className="sidebar-brand-text">Saarthi.ai</span>}
                <button
                    className="sidebar-toggle"
                    onClick={() => setCollapsed(!collapsed)}
                    aria-label="Toggle sidebar"
                >
                    {collapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
                </button>
            </div>

            {/* Navigation */}
            <nav className="sidebar-nav">
                <div className="sidebar-nav-group">
                    {role === 'admin' && <NavLink to="/product"
                        className={({ isActive }) => "sidebar-link" + (isActive ? " active" : "")}
                        aria-label="Platform analytics">
                        <BarChart3 size={20} />
                        {!collapsed && <span>Platform analytics</span>}
                    </NavLink>}
                    {navItems.map((item, idx) => {
                        if (role === 'student' && item.path === '/videos') return null;
                        const Icon = ICON_MAP[item.path] || item.icon;
                        const isActive = location.pathname.startsWith(item.path);
                        const isDragOver = dragOverIdx === idx;
                        return (
                            <div
                                key={item.path}
                                className={`sidebar-drag-wrapper ${isDragOver ? 'sidebar-drag-over' : ''}`}
                                draggable={!collapsed}
                                onDragStart={() => handleDragStart(idx)}
                                onDragOver={(e) => handleDragOver(e, idx)}
                                onDrop={(e) => handleDrop(e, idx)}
                                onDragEnd={handleDragEnd}
                            >
                                {!collapsed && (
                                    <span className="sidebar-drag-handle" aria-hidden="true">
                                        <GripVertical size={14} />
                                    </span>
                                )}
                                <NavLink
                                    to={item.path}
                                    className={`sidebar-link ${isActive ? 'active' : ''}`}
                                    title={collapsed ? item.label : undefined}
                                >
                                    <Icon size={20} />
                                    {!collapsed && <span>{item.label}</span>}
                                    {!collapsed && item.badge && (
                                        <span className="sidebar-badge">{item.badge}</span>
                                    )}
                                </NavLink>
                            </div>
                        );
                    })}
                </div>

                {/* Bottom nav */}
                <div className="sidebar-nav-bottom">
                    {!collapsed && !isTeacher && (
                        <div className="sidebar-study-card">
                            <div className="sidebar-study-icon"><Flame size={18} /></div>
                            <div>
                                <p className="sidebar-study-title">
                                    {streak ? `${streak} Day Streak!` : 'Start a streak'}
                                </p>
                                <p className="sidebar-study-sub">
                                    {streak ? 'Keep learning daily' : 'Take a quiz or ask the tutor today'}
                                </p>
                            </div>
                        </div>
                    )}
                    {bottomItems.map((item) => {
                        const Icon = item.icon;
                        const isActive = location.pathname.startsWith(item.path);
                        return (
                            <NavLink
                                key={item.path}
                                to={item.path}
                                className={`sidebar-link ${isActive ? 'active' : ''}`}
                                title={collapsed ? item.label : undefined}
                            >
                                <Icon size={20} />
                                {!collapsed && <span>{item.label}</span>}
                            </NavLink>
                        );
                    })}
                </div>
            </nav>
        </aside>
    );
}

