/** Backend sign-in. The token is held for the session only, and only ever sent as a Bearer header (no cookies). */
import { storage } from '../platform';

export type AuthMode = 'none' | 'local' | 'cognito';
const live = import.meta.env.VITE_API_MODE === 'live';
export const AUTH_MODE: AuthMode = !live ? 'none'
  : (['none', 'local', 'cognito'] as const).find((m) => m === import.meta.env.VITE_AUTH_MODE) ?? 'local';

const TOKEN_KEY = 'fp_token';
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export const getToken = (): string | null => storage.get(TOKEN_KEY);
export const subscribeToken = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };

// ----- "Try as a guest": the app without an account. The backend answers guests' chat, map and place requests (infra
// requireSignIn=false) but keeps nothing for them: no profile, saved plans, meals or settings. -----
const GUEST_KEY = 'fp_guest';
/** Off with VITE_GUEST=0 (a backend that still requires sign-in). */
export const GUEST_ENABLED = AUTH_MODE !== 'none' && import.meta.env.VITE_GUEST !== '0';
/** Trying the app without an account (and not signed in). */
export const isGuest = (): boolean => GUEST_ENABLED && !getToken() && storage.get(GUEST_KEY) === '1';
/** Signed in to a real account: the profile, saved plans and meals exist. */
export const hasAccount = (): boolean => AUTH_MODE !== 'none' && !isGuest();
export function startGuest(): void {
  storage.set(GUEST_KEY, '1');
  emit();
}
/** Which sign-in page a guest leaving guest mode asked for (read once by the sign-in gate). */
let wanted: 'signin' | 'signup' | undefined;
export const takeWantedStep = () => { const w = wanted; wanted = undefined; return w; };
/** From guest mode to the sign-in (or create-account) page. The conversation stays: the backend gives a guest's
 * conversation to the account they sign in to. */
export function leaveGuest(step: 'signin' | 'signup' = 'signin'): void {
  wanted = step;
  storage.remove(GUEST_KEY);
  emit();
}

/** Token rejected by the server: ask again, but keep the conversation so it continues after signing back in. */
export function clearToken(): void {
  storage.remove(TOKEN_KEY);
  emit();
}

/** A full reload, so nothing from this person's conversation stays in memory on a shared device. */
export function signOut(): void {
  storage.remove('fp_session');
  storage.remove(TOKEN_KEY);
  storage.remove(GUEST_KEY);
  window.location.replace('/');
}

export type AuthErrorCode = 'wrong' | 'network' | 'unconfirmed' | 'exists' | 'password' | 'codeWrong' | 'expired' | 'limit' | 'invalid';

export class SignInError extends Error {
  constructor(readonly code: AuthErrorCode) { super(code); }
}

/** Self-registration (Cognito SignUp + email code). Shown only when the user pool allows it (infra selfSignUp=true). */
export const SIGN_UP_ENABLED = AUTH_MODE === 'cognito' && import.meta.env.VITE_COGNITO_SIGN_UP === '1';

const COGNITO_ERRORS: Record<string, AuthErrorCode> = {
  NotAuthorizedException: 'wrong', UserNotFoundException: 'wrong', UserNotConfirmedException: 'unconfirmed',
  UsernameExistsException: 'exists', InvalidPasswordException: 'password', CodeMismatchException: 'codeWrong',
  ExpiredCodeException: 'expired', LimitExceededException: 'limit', TooManyRequestsException: 'limit',
  TooManyFailedAttemptsException: 'limit', CodeDeliveryFailureException: 'limit', AliasExistsException: 'exists',
};

/** One Cognito user-pool API call. Needs no SDK, so it runs the same in a WebView. */
async function cognito(action: string, payload: object, invalid: AuthErrorCode = 'password',
  clientId: string = import.meta.env.VITE_COGNITO_CLIENT_ID): Promise<Record<string, any>> {
  const region = import.meta.env.VITE_COGNITO_REGION;
  let res: Response;
  try {
    res = await fetch(`https://cognito-idp.${region}.amazonaws.com/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-amz-json-1.1', 'X-Amz-Target': `AWSCognitoIdentityProviderService.${action}` },
      // calls made with an AccessToken (the signed-in account) take no ClientId
      body: JSON.stringify('AccessToken' in payload ? payload : { ClientId: clientId, ...payload }),
    });
  } catch {
    throw new SignInError('network');
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const type = String(body?.__type ?? '').split('#').pop() ?? '';
    // InvalidParameterException: on sign-up almost always a password the policy rejects; on account edits a bad email/phone
    // expired or revoked token: sign in again (a wrong current password in ChangePassword is the same type, not a token problem)
    if (type === 'NotAuthorizedException' && 'AccessToken' in payload && /token/i.test(String(body?.message ?? ''))) clearToken();
    throw new SignInError(COGNITO_ERRORS[type] ?? (type === 'InvalidParameterException' ? invalid : 'network'));
  }
  return body;
}

export async function signUp(email: string, password: string): Promise<void> {
  await cognito('SignUp', { Username: email, Password: password, UserAttributes: [{ Name: 'email', Value: email }] });
}

export async function confirmSignUp(email: string, code: string): Promise<void> {
  await cognito('ConfirmSignUp', { Username: email, ConfirmationCode: code });
}

export async function resendCode(email: string): Promise<void> {
  await cognito('ResendConfirmationCode', { Username: email });
}

/** Forgot password: Cognito emails a code. With prevent_user_existence_errors it does not reveal unknown emails. */
export async function forgotPassword(email: string): Promise<void> {
  await cognito('ForgotPassword', { Username: email });
}

export async function resetPassword(email: string, code: string, password: string): Promise<void> {
  await cognito('ConfirmForgotPassword', { Username: email, ConfirmationCode: code, Password: password });
}

async function loginLocal(base: string, username: string, password: string): Promise<string> {
  const res = await fetch(`${base}/api/auth/login`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password }),
  });
  if (!res.ok) throw new SignInError(res.status === 401 ? 'wrong' : 'network');
  return (await res.json()).access_token;
}

/** USER_PASSWORD_AUTH, the flow infra/stacks/auth.py enables. */
async function loginCognito(username: string, password: string): Promise<string> {
  const body = await cognito('InitiateAuth', { AuthFlow: 'USER_PASSWORD_AUTH', AuthParameters: { USERNAME: username, PASSWORD: password } }, 'wrong');
  const token = body?.AuthenticationResult?.AccessToken;
  if (!token) throw new SignInError('wrong');   // a challenge (e.g. NEW_PASSWORD_REQUIRED) the app cannot answer
  return token;
}

export async function signIn(base: string, username: string, password: string): Promise<void> {
  let token: string;
  try {
    token = AUTH_MODE === 'cognito' ? await loginCognito(username, password) : await loginLocal(base, username, password);
  } catch (e) {
    throw e instanceof SignInError ? e : new SignInError('network');
  }
  storage.set(TOKEN_KEY, token);
  storage.remove(GUEST_KEY);
  emit();
}

// ----- the signed-in account's contact details (Cognito attributes; email is also the sign-in name) -----
export interface Contact { email: string; emailVerified: boolean; phone: string }

const accessToken = (): string => {
  const token = getToken();
  if (!token) throw new SignInError('wrong');
  return token;
};

export async function getContact(): Promise<Contact> {
  const body = await cognito('GetUser', { AccessToken: accessToken() });
  const attr = (name: string) => (body.UserAttributes as { Name: string; Value: string }[] | undefined)?.find((a) => a.Name === name)?.Value ?? '';
  return { email: attr('email'), emailVerified: attr('email_verified') === 'true', phone: attr('phone_number') };
}

/** Sends a code to the new address. The pool keeps the old email for sign-in until the code is confirmed. */
export async function changeEmail(email: string): Promise<void> {
  await cognito('UpdateUserAttributes', { AccessToken: accessToken(), UserAttributes: [{ Name: 'email', Value: email }] }, 'invalid');
}

export async function verifyEmail(code: string): Promise<void> {
  await cognito('VerifyUserAttribute', { AccessToken: accessToken(), AttributeName: 'email', Code: code }, 'invalid');
}

export async function resendEmailCode(): Promise<void> {
  await cognito('GetUserAttributeVerificationCode', { AccessToken: accessToken(), AttributeName: 'email' }, 'invalid');
}

/** Needs the current password; Cognito applies the pool's password rules to the new one. */
export async function changePassword(current: string, next: string): Promise<void> {
  await cognito('ChangePassword', { AccessToken: accessToken(), PreviousPassword: current, ProposedPassword: next });
}

/** E.164 (+15551234567). Stored unverified: FoodPath sends no texts yet. An empty value removes the number. */
export async function setPhone(phone: string): Promise<void> {
  if (!phone) await cognito('DeleteUserAttributes', { AccessToken: accessToken(), UserAttributeNames: ['phone_number'] }, 'invalid');
  else await cognito('UpdateUserAttributes', { AccessToken: accessToken(), UserAttributes: [{ Name: 'phone_number', Value: phone }] }, 'invalid');
}

/** US numbers typed as 317-555-0142 or (317) 555 0142 become +13175550142; anything else must already start with +. */
export function toE164(raw: string): string | null {
  const t = raw.trim();
  if (!t) return '';
  const digits = t.replace(/\D/g, '');
  if (t.startsWith('+')) return /^\d{8,15}$/.test(digits) ? `+${digits}` : null;
  if (digits.length === 10) return `+1${digits}`;
  if (digits.length === 11 && digits.startsWith('1')) return `+${digits}`;
  return null;
}

// ----- "I run a food pantry": the pantry inventory CMS's own accounts (a separate user pool), signed in on this page -----
/** Pantry staff sign in here too; the token goes where the CMS app (/cms/) reads it, and the browser moves there. The two
 * account systems stay separate: a FoodPath account cannot open the CMS, and a pantry account cannot use the app. */
export const PROVIDER_SIGN_IN = AUTH_MODE === 'local' || (AUTH_MODE === 'cognito' && !!import.meta.env.VITE_CMS_COGNITO_CLIENT_ID);
const CMS_TOKEN_KEY = 'fpcms_token';
/** /cms/index.html, not /cms/: the iOS app serves its own index.html for any path without a file name. */
export const CMS_URL = '/cms/index.html';

/** The first sign-in with the temporary password an administrator's account was created with: choose a new one. */
export class NewPasswordRequired extends Error {
  constructor(readonly session: string, readonly username: string) { super('new password required'); }
}

const cmsCognito = (action: string, payload: object, invalid: AuthErrorCode = 'password') =>
  cognito(action, payload, invalid, import.meta.env.VITE_CMS_COGNITO_CLIENT_ID);

/** The move to the CMS (a full page load); tests replace `open`. */
export const leave = { open: (url: string) => window.location.assign(url) };

function openCms(token: string): void {
  storage.set(CMS_TOKEN_KEY, token);
  leave.open(CMS_URL);
}

export async function providerSignIn(base: string, email: string, password: string): Promise<void> {
  let token: string | undefined;
  try {
    if (AUTH_MODE === 'cognito') {
      const body = await cmsCognito('InitiateAuth', { AuthFlow: 'USER_PASSWORD_AUTH', AuthParameters: { USERNAME: email, PASSWORD: password } }, 'wrong');
      if (body.ChallengeName === 'NEW_PASSWORD_REQUIRED') throw new NewPasswordRequired(body.Session, email);
      token = body?.AuthenticationResult?.AccessToken;
    } else {                     // local runs: the backend's stand-in for the CMS pool
      const res = await fetch(`${base}/api/cms/auth/login`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password }),
      });
      if (!res.ok) throw new SignInError(res.status === 401 || res.status === 403 ? 'wrong' : 'network');
      token = (await res.json()).access_token;
    }
  } catch (e) {
    throw e instanceof SignInError || e instanceof NewPasswordRequired ? e : new SignInError('network');
  }
  if (!token) throw new SignInError('wrong');
  openCms(token);
}

export async function providerNewPassword(challenge: NewPasswordRequired, password: string): Promise<void> {
  const body = await cmsCognito('RespondToAuthChallenge', {
    ChallengeName: 'NEW_PASSWORD_REQUIRED', Session: challenge.session,
    ChallengeResponses: { USERNAME: challenge.username, NEW_PASSWORD: password },
  });
  const token = body?.AuthenticationResult?.AccessToken;
  if (!token) throw new SignInError('expired');
  openCms(token);
}

export async function providerForgotPassword(email: string): Promise<void> {
  await cmsCognito('ForgotPassword', { Username: email });
}

export async function providerResetPassword(email: string, code: string, password: string): Promise<void> {
  await cmsCognito('ConfirmForgotPassword', { Username: email, ConfirmationCode: code, Password: password });
}
