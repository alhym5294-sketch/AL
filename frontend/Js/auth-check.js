// Authentication check for protected pages
// Must be loaded after api-client.js

async function checkAuthentication() {
    const accessToken = localStorage.getItem('accessToken');
    const currentUser = localStorage.getItem('currentUser');

    if (!accessToken || !currentUser) {
        redirectToLogin();
        return false;
    }

    // Verify token is still valid
    try {
        const response = await window.api.request('/auth/me/');
        if (!response.ok) {
            clearAuthAndRedirect();
            return false;
        }
        return true;
    } catch (error) {
        console.error('Auth check failed:', error);
        clearAuthAndRedirect();
        return false;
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

// Auto-check on page load
if (typeof window !== 'undefined' && window.api) {
    checkAuthentication();
}
