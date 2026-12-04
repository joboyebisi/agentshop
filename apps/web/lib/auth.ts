'use client';
import { Amplify } from 'aws-amplify';
import { confirmResetPassword, confirmSignUp, fetchAuthSession, fetchUserAttributes, getCurrentUser, resendSignUpCode, resetPassword,
  signIn, signInWithRedirect, signOut, signUp } from 'aws-amplify/auth';
import 'aws-amplify/auth/enable-oauth-listener';
import { getConfig } from './config';

let configured: Promise<boolean> | null = null;

/** Configure Amplify once. Returns whether Google sign-in is available. */
export function configureAuth(): Promise<boolean> {
  configured ??= (async () => {
    const c = await getConfig();
    const origin = window.location.origin;
    Amplify.configure({ Auth: { Cognito: {
      userPoolId: c.userPoolId, userPoolClientId: c.userPoolClientId,
      loginWith: c.authDomain ? { email: true, oauth: {
        domain: c.authDomain, scopes: ['openid', 'email', 'profile'], responseType: 'code',
        redirectSignIn: [`${origin}/auth/callback/`], redirectSignOut: [`${origin}/`],
      } } : { email: true },
    } } });
    return Boolean(c.authDomain && c.googleEnabled);
  })();
  return configured;
}

/** ID token for the API Gateway Cognito authorizer, or null when signed out. */
export async function idToken(): Promise<string | null> {
  await configureAuth();
  try {
    await getCurrentUser();
    return (await fetchAuthSession()).tokens?.idToken?.toString() ?? null;
  } catch { return null; }
}

export async function profile(): Promise<{ email?: string; name?: string; picture?: string } | null> {
  await configureAuth();
  try {
    const a = await fetchUserAttributes();
    return { email: a.email, name: [a.given_name, a.family_name].filter(Boolean).join(' ') || undefined, picture: a.picture };
  } catch { return null; }
}

const RETURN_KEY = 'agentshop:returnTo';

/** Google via Cognito. Remembers where to come back to after the round trip. */
export async function signInWithGoogle(returnTo: string): Promise<void> {
  await configureAuth();
  sessionStorage.setItem(RETURN_KEY, returnTo);
  await signInWithRedirect({ provider: 'Google' });
}

export function takeReturnTo(): string {
  const r = sessionStorage.getItem(RETURN_KEY) || '/account/';
  sessionStorage.removeItem(RETURN_KEY);
  return r.startsWith('/') && !r.startsWith('//') ? r : '/account/'; // never redirect off-site
}

export { confirmResetPassword, confirmSignUp, resendSignUpCode, resetPassword, signIn, signOut, signUp };
