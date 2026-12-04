'use client';
import { FormEvent, useEffect, useState } from 'react';
import { Loader2, Mail } from 'lucide-react';
import { BRAND } from '@/lib/brand';
import { configureAuth, confirmResetPassword, confirmSignUp, resendSignUpCode, resetPassword, signIn, signInWithGoogle, signUp } from '@/lib/auth';

type Mode = 'in' | 'up' | 'code' | 'forgot' | 'reset';

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
      <path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.6 5.4 2.6 13.3l7.9 6.1C12.4 13.7 17.7 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.1 24.6c0-1.6-.1-3.1-.4-4.6H24v9.1h12.4c-.5 2.9-2.2 5.3-4.6 7l7.4 5.7c4.3-4 6.9-9.9 6.9-17.2z" />
      <path fill="#FBBC05" d="M10.5 28.6c-.5-1.4-.8-3-.8-4.6s.3-3.2.8-4.6l-7.9-6.1C1 16.6 0 20.2 0 24s1 7.4 2.6 10.7l7.9-6.1z" />
      <path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.4-5.7c-2.1 1.4-4.8 2.3-8.5 2.3-6.3 0-11.6-4.2-13.5-10l-7.9 6.1C6.6 42.6 14.6 48 24 48z" />
    </svg>
  );
}

/** Sign in or create an account. Google, or email + password with an emailed code. */
export default function AuthPanel({ onDone, returnTo, title }: { onDone: () => void; returnTo: string; title?: string }) {
  const [mode, setMode] = useState<Mode>('in');
  const [google, setGoogle] = useState(false);
  const [email, setEmail] = useState(''); const [password, setPassword] = useState(''); const [code, setCode] = useState('');
  const [err, setErr] = useState(''); const [note, setNote] = useState(''); const [busy, setBusy] = useState(false);
  useEffect(() => { configureAuth().then(setGoogle); }, []);

  async function go(e: FormEvent) {
    e.preventDefault(); setErr(''); setNote(''); setBusy(true);
    try {
      if (mode === 'in') { await signIn({ username: email, password }); onDone(); }
      else if (mode === 'up') { await signUp({ username: email, password, options: { userAttributes: { email } } }); setMode('code'); setNote(`We sent a code to ${email}.`); }
      else if (mode === 'code') { await confirmSignUp({ username: email, confirmationCode: code }); await signIn({ username: email, password }); onDone(); }
      else if (mode === 'forgot') { await resetPassword({ username: email }); setMode('reset'); setNote(`If ${email} has an account, we sent it a reset code.`); }
      else { await confirmResetPassword({ username: email, confirmationCode: code, newPassword: password }); setMode('in'); setNote('Password changed. Sign in with the new one.'); }
    } catch (x) {
      const m = x instanceof Error ? x.message : 'Something went wrong';
      setErr(/UserNotConfirmed/i.test(String((x as { name?: string }).name)) ? 'Confirm your email first. Enter the code we sent.' : m);
      if (/UserNotConfirmed/i.test(String((x as { name?: string }).name))) setMode('code');
    }
    setBusy(false);
  }

  const heading = { in: title ?? `Sign in to ${BRAND.name}`, up: `Create your ${BRAND.name} account`, code: 'Check your email', forgot: 'Reset your password', reset: 'Choose a new password' }[mode];
  return (
    <div className="panel auth">
      <h3>{heading}</h3>
      {google && (mode === 'in' || mode === 'up') && (
        <>
          <button type="button" className="btn ghost google" onClick={() => signInWithGoogle(returnTo)}><GoogleMark />Continue with Google</button>
          <div className="or" role="separator"><span>or use email</span></div>
        </>
      )}
      <form onSubmit={go} className="auth-form">
        <label>Email<input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
        {(mode === 'in' || mode === 'up' || mode === 'reset') && (
          <label>{mode === 'reset' ? 'New password' : 'Password'}
            <input type="password" required minLength={mode === 'in' ? 1 : 12} value={password} onChange={(e) => setPassword(e.target.value)}
                   autoComplete={mode === 'in' ? 'current-password' : 'new-password'} />
            {mode !== 'in' && <small className="muted">At least 12 characters, with upper and lower case letters and a number.</small>}
          </label>
        )}
        {(mode === 'code' || mode === 'reset') && <label>Code<input required inputMode="numeric" value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" /></label>}
        <button className="btn" disabled={busy}>{busy ? <Loader2 size={16} className="spin-icon" aria-hidden /> : <Mail size={16} aria-hidden />}
          {{ in: 'Sign in', up: 'Create account', code: 'Confirm email', forgot: 'Send reset code', reset: 'Change password' }[mode]}</button>
      </form>
      {note && <p className="ok" role="status">{note}</p>}
      {err && <p className="err" role="alert">{err}</p>}
      <p className="fine auth-links">
        {mode === 'in' && <><button type="button" className="link" onClick={() => setMode('up')}>Create an account</button> · <button type="button" className="link" onClick={() => setMode('forgot')}>Forgot password?</button></>}
        {mode === 'up' && <button type="button" className="link" onClick={() => setMode('in')}>Have an account? Sign in</button>}
        {mode === 'code' && <button type="button" className="link" onClick={async () => { await resendSignUpCode({ username: email }); setNote('New code sent.'); }}>Resend code</button>}
        {(mode === 'forgot' || mode === 'reset') && <button type="button" className="link" onClick={() => setMode('in')}>Back to sign in</button>}
      </p>
    </div>
  );
}
