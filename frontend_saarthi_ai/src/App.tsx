import { useEffect, type ReactElement } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation, useParams } from 'react-router-dom';
import AppShell from './components/layout/AppShell';
import AIChatbot from './components/AIChatbot';
import { ToastProvider } from './components/Toast';
import LandingPage from './pages/Landing';
import LoginPage from './pages/auth/Login';
import SignupPage from './pages/auth/Signup';
import DashboardPage from './pages/Dashboard';
import CoursesPage from './pages/Courses';
import CourseDetailPage from './pages/CourseDetail';
import ChatPage from './pages/Chat';
import QuizPage from './pages/Quiz';
import CodeLabPage from './pages/CodeLab';
import Submissions from './pages/Submissions';
import VideosPage from './pages/Videos';
import VideoPlayerPage from './pages/VideoPlayer';
import ProgressPage from './pages/Progress';
import ProductPage from './pages/Product';
import StudyMaterialPage from './pages/StudyMaterial';
import SearchPage from './pages/Search';
import SettingsPage from './pages/settings/Settings';
import QAReviewPage from './pages/QAReview';
import AskNotesPage from './pages/AskNotes';
import { useAuthStore } from './stores/auth.store';
import './stores/settings.store'; // Initialize settings (theme/font) on load

function App() {
  const restoreSession = useAuthStore((s) => s.restoreSession);
  const clearSession = useAuthStore((s) => s.clearSession);
  useEffect(() => {
    restoreSession();
    const onAuthExpired = () => clearSession();
    window.addEventListener('saarthi:auth-expired', onAuthExpired);
    return () => window.removeEventListener('saarthi:auth-expired', onAuthExpired);
  }, [restoreSession, clearSession]);

  return (
    <BrowserRouter basename={import.meta.env.BASE_URL.replace(/\/$/, '')}>
      <ToastProvider>
      <Routes>
        {/* Public Routes */}
        <Route path="/" element={<LandingPage />} />
        <Route path="/login" element={<PublicOnly><LoginPage /></PublicOnly>} />
        <Route path="/signup" element={<PublicOnly><SignupPage /></PublicOnly>} />

        {/* App Routes (with Sidebar + Topbar layout) */}
        <Route element={<ProtectedLayout />}>
          <Route path="/dashboard" element={<StudentOnly><DashboardPage /></StudentOnly>} />
          <Route path="/courses" element={<CoursesPage />} />
          <Route path="/join" element={<JoinRedirect />} />
          <Route path="/courses/join" element={<JoinRedirect />} />
          <Route path="/courses/:id" element={<CourseDetailPage />} />
          <Route path="/courses/:id/assignments/:assignmentId" element={<LegacyAssignmentRedirect />} />
          <Route path="/chat" element={<StudentOnly><ChatPage /></StudentOnly>} />
          <Route path="/quiz" element={<StudentOnly><QuizPage /></StudentOnly>} />
          {/* Teachers use it too: they review their students' submissions here. */}
          <Route path="/code-lab" element={<CodeLabPage />} />
          <Route path="/coding-submissions" element={<Submissions />} />
          <Route path="/videos" element={<VideoLibraryRoute />} />
          <Route path="/videos/:id" element={<VideoPlayerPage />} />
          <Route path="/courses/:courseId/videos/:id" element={<VideoPlayerPage />} />
          <Route path="/progress" element={<ProgressPage />} />
          <Route path="/product" element={<ProductPage />} />
          <Route path="/notes" element={<Navigate to="/study-material" replace />} />
          <Route path="/study-material" element={<StudentOnly><StudyMaterialPage /></StudentOnly>} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/ask-notes" element={<AskNotesPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/qa-review" element={<QAReviewerOnly><QAReviewPage /></QAReviewerOnly>} />
        </Route>

        {/* Fallback */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>

      {/* Global Floating AI Chatbot - visible on all pages */}
      <GlobalChatbot />
      </ToastProvider>
    </BrowserRouter>
  );
}

function ProtectedLayout() {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const isRestoring = useAuthStore((s) => s.isRestoring);
  if (isRestoring) return null;
  if (!isAuthenticated) return <Navigate to="/login" replace />;
  return <AppShell />;
}

function PublicOnly({ children }: { children: ReactElement }) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const isRestoring = useAuthStore((s) => s.isRestoring);
  if (isRestoring) return null;
  if (isAuthenticated) return <Navigate to="/dashboard" replace />;
  return children;
}

/** Invite links (/join?code=…) hand the code to the Courses page, which joins automatically. */
function JoinRedirect() {
  const { search } = useLocation();
  return <Navigate to={`/courses${search}`} replace />;
}

function VideoLibraryRoute() {
  const role = useAuthStore((s) => s.user?.role);
  return role === "student" ? <Navigate to="/courses" replace /> : <VideosPage />;
}

function LegacyAssignmentRedirect() {
  const { id, assignmentId } = useParams();
  if (!id || !assignmentId || !/^\d+$/.test(id) || !/^\d+$/.test(assignmentId)) {
    return <Navigate to="/courses" replace />;
  }
  return <Navigate to={`/courses/${id}?tab=classwork&assignment=${assignmentId}`} replace />;
}

/** Student-only pages: teachers land on their class analytics instead,
 * QA reviewers land on their own dashboard instead. */
function StudentOnly({ children }: { children: ReactElement }) {
  const role = useAuthStore((s) => s.user?.role);
  if (role === 'teacher') return <Navigate to="/progress" replace />;
  if (role === 'qa_reviewer') return <Navigate to="/qa-review" replace />;
  return children;
}

/** QA reviewer dashboard: restricted to qa_reviewer/admin — everyone else
 * (student, teacher) is sent back to their own dashboard landing. */
function QAReviewerOnly({ children }: { children: ReactElement }) {
  const role = useAuthStore((s) => s.user?.role);
  if (role !== 'qa_reviewer' && role !== 'admin') return <Navigate to="/dashboard" replace />;
  return children;
}

function GlobalChatbot() {
  const location = useLocation();
  const role = useAuthStore((s) => s.user?.role);
  if (role === 'teacher' || role === 'qa_reviewer') return null;
  if (location.pathname === '/login' || location.pathname === '/signup') return null;
  return <AIChatbot />;
}

export default App;
