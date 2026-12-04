'use client';
import { useEffect, useState } from 'react';
import { Hub } from 'aws-amplify/utils';
import { configureAuth, idToken, takeReturnTo } from '@/lib/auth';

/** Google sign-in lands here. Amplify exchanges the code for tokens, then we go back to where the user started. */
export default function AuthCallback() {
  const [err, setErr] = useState('');
  useEffect(() => {
    let done = false;
    const finish = () => { if (!done) { done = true; window.location.replace(takeReturnTo()); } };
    const stop = Hub.listen('auth', ({ payload }) => {
      if (payload.event === 'signInWithRedirect') finish();
      if (payload.event === 'signInWithRedirect_failure') setErr('Google sign-in did not complete. Please try again.');
    });
    configureAuth().then(async () => { if (await idToken()) finish(); });
    const params = new URLSearchParams(window.location.search);
    if (params.get('error')) setErr(params.get('error_description') ?? 'Sign-in was cancelled.');
    return stop;
  }, []);
  return err ? <p className="err" role="alert">{err} <a href="/account/">Back</a></p> : <p className="wait"><span className="pulse" aria-hidden />Signing you in…</p>;
}
