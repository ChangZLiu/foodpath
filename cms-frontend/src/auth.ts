/** Sign-in for pantry staff: the CMS's own Cognito user pool (deployed), separate from FoodPath's, so a FoodPath
 * account cannot sign in here; or the backend's local stand-in (CMS=memory runs, POST /api/cms/auth/login).
 * The access token lives in sessionStorage only (closing the tab signs out) and is sent only as a Bearer header. */

export type AuthMode = 'local' | 'cognito';
export const AUTH_MODE: AuthMode = import.meta.env.VITE_AUTH_MODE === 'cognito' ? 'cognito' : 'local';

const KEY = 'fpcms_token';

export function getToken(): string | null {
  try { return sessionStorage.getItem(KEY); } catch { return null; }
}

function setToken(t: string): void {
  try { sessionStorage.setItem(KEY, t); } catch { /* private mode: token lives in memory for this page only */ }
  memory = t;
}

let memory: string | null = null;
export const token = (): string | null => getToken() ?? memory;

/** Forgets the token without leaving the page (a refused account stays on the sign-in screen with the reason). */
export function clearSession(): void {
  try { sessionStorage.removeItem(KEY); } catch { /* ignore */ }
  memory = null;
}

/** The FoodPath app's sign-in page with "I run a food pantry" chosen (deployed builds); unset in local runs, where the CMS
 * shows its own sign-in page (the two dev servers are separate origins and cannot share the token). */
export const SIGN_IN_URL: string = import.meta.env.VITE_SIGN_IN_URL ?? '';

/** Back to the shared sign-in page, with the reason when the CMS refused the account. */
export function toSignIn(notice = ''): void {
  window.location.replace(SIGN_IN_URL + (notice ? `&notice=${encodeURIComponent(notice)}` : ''));
}

export function signOut(): void {
  clearSession();
  if (SIGN_IN_URL) toSignIn();
  else window.location.replace(import.meta.env.BASE_URL);
}

export class AuthError extends Error {}

/** A first sign-in with the temporary password Cognito emailed: the caller must choose a new password. */
export class NewPasswordRequired extends Error {
  constructor(readonly session: string, readonly username: string) { super('new password required'); }
}

const MESSAGES: Record<string, string> = {
  NotAuthorizedException: 'Wrong email or password.',
  UserNotFoundException: 'Wrong email or password.',
  InvalidPasswordException: 'That password is too weak: use at least 10 characters with upper and lower case letters and a number.',
  LimitExceededException: 'Too many attempts. Wait a few minutes and try again.',
  TooManyRequestsException: 'Too many attempts. Wait a few minutes and try again.',
  CodeMismatchException: 'That code is not right.',
  ExpiredCodeException: 'That code has expired. Ask for a new one.',
  PasswordResetRequiredException: 'Your password must be reset. Use "Forgot password".',
};

async function cognito(action: string, payload: object): Promise<Record<string, any>> {
  let res: Response;
  try {
    res = await fetch(`https://cognito-idp.${import.meta.env.VITE_COGNITO_REGION}.amazonaws.com/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-amz-json-1.1', 'X-Amz-Target': `AWSCognitoIdentityProviderService.${action}` },
      body: JSON.stringify({ ClientId: import.meta.env.VITE_COGNITO_CLIENT_ID, ...payload }),
    });
  } catch {
    throw new AuthError('No connection. Check the network and try again.');
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const type = String(body?.__type ?? '').split('#').pop() ?? '';
    throw new AuthError(MESSAGES[type] ?? (type === 'InvalidParameterException' ? String(body?.message ?? 'Invalid input.') : 'Sign-in failed. Try again.'));
  }
  return body;
}

export async function signIn(username: string, password: string): Promise<void> {
  if (AUTH_MODE === 'local') {
    const res = await fetch('/api/cms/auth/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: username, password }),
    }).catch(() => null);
    if (!res) throw new AuthError('No connection to the server.');
    if (!res.ok) throw new AuthError('Wrong email or password.');
    setToken((await res.json()).access_token);
    return;
  }
  const body = await cognito('InitiateAuth', { AuthFlow: 'USER_PASSWORD_AUTH', AuthParameters: { USERNAME: username, PASSWORD: password } });
  if (body.ChallengeName === 'NEW_PASSWORD_REQUIRED') throw new NewPasswordRequired(body.Session, username);
  const t = body?.AuthenticationResult?.AccessToken;
  if (!t) throw new AuthError('This account needs a sign-in step the CMS does not support. Contact your administrator.');
  setToken(t);
}

export async function completeNewPassword(challenge: NewPasswordRequired, password: string): Promise<void> {
  const body = await cognito('RespondToAuthChallenge', {
    ChallengeName: 'NEW_PASSWORD_REQUIRED', Session: challenge.session,
    ChallengeResponses: { USERNAME: challenge.username, NEW_PASSWORD: password },
  });
  const t = body?.AuthenticationResult?.AccessToken;
  if (!t) throw new AuthError('Could not finish signing in. Try again.');
  setToken(t);
}

export async function forgotPassword(email: string): Promise<void> {
  await cognito('ForgotPassword', { Username: email });
}

export async function resetPassword(email: string, code: string, password: string): Promise<void> {
  await cognito('ConfirmForgotPassword', { Username: email, ConfirmationCode: code, Password: password });
}
