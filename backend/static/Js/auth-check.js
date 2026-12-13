// Authentication check for protected pages
// Must be loaded after api-client.js

let authCheckInProgress = false;
let authCheckAttempts = 0;
const MAX_AUTH_CHECK_ATTEMPTS = 2;

async function checkAuthentication() {
    // Prevent multiple concurrent auth checks
    if (authCheckInProgress) {
        return false;
    }
    authCheckInProgress = true;

    const accessToken = localStorage.getItem('accessToken');
    const currentUser = localStorage.getItem('currentUser');

    if (!accessToken || !currentUser) {
        authCheckInProgress = false;
        redirectToLogin();
        return false;
    }

    // Verify token is still valid
    try {
        const response = await window.api.request('/auth/me/');
        if (response.ok) {
            authCheckInProgress = false;
            authCheckAttempts = 0; // Reset attempts on success
            return true;
        } else if (response.status === 401) {
            // Token invalid - clear and redirect
            authCheckInProgress = false;
            clearAuthAndRedirect();
            return false;
        } else {
            // Other error - retry or proceed if this is a retry
            authCheckAttempts++;
            if (authCheckAttempts < MAX_AUTH_CHECK_ATTEMPTS) {
                console.warn(`Auth check failed (attempt ${authCheckAttempts}), retrying...`);
                setTimeout(() => {
                    authCheckInProgress = false;
                    checkAuthentication();
                }, 1000);
                return false;
            } else {
                // Too many failures - redirect
                authCheckInProgress = false;
                clearAuthAndRedirect();
                return false;
            }
        }
    } catch (error) {
        console.error('Auth check failed:', error);
        authCheckAttempts++;
        if (authCheckAttempts < MAX_AUTH_CHECK_ATTEMPTS) {
            console.warn(`Auth check error (attempt ${authCheckAttempts}), retrying...`);
            setTimeout(() => {
                authCheckInProgress = false;
                checkAuthentication();
            }, 1000);
            return false;
        } else {
            // Too many failures - redirect
            authCheckInProgress = false;
            clearAuthAndRedirect();
            return false;
        }
    }
}

function clearAuthAndRedirect() {
    localStorage.removeItem('accessToken');
    localStorage.removeItem('refreshToken');
    localStorage.removeItem('currentUser');
    redirectToLogin();
}

function redirectToLogin() {
    const currentPath = window.location.pathname;
    const searchParams = new URLSearchParams(window.location.search);
    const existingNext = searchParams.get('next');

    // Only set next if not already set to avoid loops
    if (!existingNext && !currentPath.includes('login.html')) {
        window.location.href = 'login.html?next=' + encodeURIComponent(currentPath);
    } else if (!currentPath.includes('login.html')) {
        window.location.href = 'login.html';
    }
}

// Auto-check on page load with a small delay to allow the page to render first
if (typeof window !== 'undefined' && window.api) {
    // Delay auth check to prevent immediate redirect race conditions
    setTimeout(() => {
        checkAuthentication();
    }, 500);
}
