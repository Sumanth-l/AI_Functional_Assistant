import { useState } from 'react';
import { ArrowRight, Code2, Eye, EyeOff, LockKeyhole, Mail } from 'lucide-react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import '../auth.css';

export default function Login() {
  const { user, loading, login } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  if (loading) return <div className="auth-loading">Restoring your session…</div>;
  if (user) return <Navigate to="/" replace />;

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    if (!email.trim() || !password) return setError('Enter your email and password.');
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) return setError('Enter a valid email address.');
    setBusy(true);
    try {
      await login({ email: email.trim(), password });
      navigate('/', { replace: true });
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Unable to sign in right now.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-decoration auth-decoration-one" /><div className="auth-decoration auth-decoration-two" />
      <Link className="auth-brand" to="/" aria-label="AI Functional Assistant"><span className="brand-mark"><Code2 size={21} /></span><span className="brand-name">function<span>al</span><small>APPLICATION ASSISTANT</small></span></Link>
      <section className="auth-card">
        <div className="auth-heading"><span className="auth-kicker">WELCOME BACK</span><h1>Sign in to your workspace</h1><p>Pick up where your team left off.</p></div>
        {error && <div className="auth-error" role="alert">{error}</div>}
        <form onSubmit={handleSubmit} noValidate>
          <label className="auth-label" htmlFor="login-email">Email address</label>
          <div className="auth-input-wrap"><Mail size={17} /><input id="login-email" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} placeholder="you@company.com" /></div>
          <div className="auth-label-row"><label className="auth-label" htmlFor="login-password">Password</label></div>
          <div className="auth-input-wrap"><LockKeyhole size={17} /><input id="login-password" type={showPassword ? 'text' : 'password'} autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} placeholder="Enter your password" /><button className="password-toggle" type="button" aria-label={showPassword ? 'Hide password' : 'Show password'} onClick={() => setShowPassword((value) => !value)}>{showPassword ? <EyeOff size={16} /> : <Eye size={16} />}</button></div>
          <button className="auth-submit" type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'} {!busy && <ArrowRight size={16} />}</button>
        </form>
        <p className="auth-switch">New to the assistant? <Link to="/register">Create an account</Link></p>
        <p className="auth-footnote">Your project workspace, ready when you are.</p>
      </section>
    </main>
  );
}
