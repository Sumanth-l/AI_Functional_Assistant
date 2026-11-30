import { useState } from 'react';
import { ArrowRight, CheckCircle2, Code2, Eye, EyeOff, LockKeyhole, Mail, UserRound } from 'lucide-react';
import { Link, Navigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import { registerUser } from '../services/authService.js';
import '../auth.css';

const passwordIsStrong = (value) => value.length >= 8 && value.length <= 128 && /[a-z]/.test(value) && /[A-Z]/.test(value) && /\d/.test(value) && /[^A-Za-z0-9]/.test(value);

export default function Register() {
  const { user, loading } = useAuth();
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);
  const [busy, setBusy] = useState(false);

  if (loading) return <div className="auth-loading">Restoring your session…</div>;
  if (user) return <Navigate to="/" replace />;

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    if (!fullName.trim() || !email.trim() || !password || !confirmPassword) return setError('Complete every field to create your account.');
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) return setError('Enter a valid email address.');
    if (!passwordIsStrong(password)) return setError('Use 8–128 characters with an uppercase letter, lowercase letter, number, and symbol.');
    if (password !== confirmPassword) return setError('The passwords do not match.');
    setBusy(true);
    try {
      await registerUser({ full_name: fullName.trim(), email: email.trim(), password });
      setSuccess(true);
    } catch (requestError) {
      const fieldErrors = requestError.response?.data?.errors;
      setError(fieldErrors ? Object.values(fieldErrors).join(' ') : requestError.response?.data?.message || requestError.userMessage || 'Unable to create your account right now.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page auth-register-page">
      <div className="auth-decoration auth-decoration-one" /><div className="auth-decoration auth-decoration-two" />
      <Link className="auth-brand" to="/" aria-label="AI Functional Assistant"><span className="brand-mark"><Code2 size={21} /></span><span className="brand-name">function<span>al</span><small>APPLICATION ASSISTANT</small></span></Link>
      <section className="auth-card">
        <div className="auth-heading"><span className="auth-kicker">CREATE YOUR WORKSPACE LOGIN</span><h1>Start with a clear view</h1><p>Create an account to get started with your team.</p></div>
        {success ? <div className="auth-success" role="status"><CheckCircle2 size={21} /><div><strong>Your account is ready.</strong><span>Sign in with your new credentials to continue.</span></div><Link to="/login">Go to sign in <ArrowRight size={14} /></Link></div> : <>
          {error && <div className="auth-error" role="alert">{error}</div>}
          <form onSubmit={handleSubmit} noValidate>
            <label className="auth-label" htmlFor="register-name">Full name</label>
            <div className="auth-input-wrap"><UserRound size={17} /><input id="register-name" type="text" autoComplete="name" maxLength={120} required value={fullName} onChange={(event) => setFullName(event.target.value)} placeholder="Your name" /></div>
            <label className="auth-label" htmlFor="register-email">Email address</label>
            <div className="auth-input-wrap"><Mail size={17} /><input id="register-email" type="email" autoComplete="email" maxLength={255} required value={email} onChange={(event) => setEmail(event.target.value)} placeholder="you@company.com" /></div>
            <label className="auth-label" htmlFor="register-password">Password</label>
            <div className="auth-input-wrap"><LockKeyhole size={17} /><input id="register-password" type={showPassword ? 'text' : 'password'} autoComplete="new-password" required value={password} onChange={(event) => setPassword(event.target.value)} placeholder="Create a strong password" /><button className="password-toggle" type="button" aria-label={showPassword ? 'Hide password' : 'Show password'} onClick={() => setShowPassword((value) => !value)}>{showPassword ? <EyeOff size={16} /> : <Eye size={16} />}</button></div>
            <div className="password-hint">8+ characters with uppercase, lowercase, number, and symbol</div>
            <label className="auth-label" htmlFor="register-confirm">Confirm password</label>
            <div className="auth-input-wrap"><LockKeyhole size={17} /><input id="register-confirm" type={showPassword ? 'text' : 'password'} autoComplete="new-password" required value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} placeholder="Enter your password again" /></div>
            <button className="auth-submit" type="submit" disabled={busy}>{busy ? 'Creating account…' : 'Create account'} {!busy && <ArrowRight size={16} />}</button>
          </form>
        </>}
        <p className="auth-switch">Already have an account? <Link to="/login">Sign in</Link></p>
        <p className="auth-footnote">By continuing, you agree to use your organization’s approved access.</p>
      </section>
    </main>
  );
}
