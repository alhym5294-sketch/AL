// بوابة الدخول / بوابة التسجيل — التحقق من صلاحية الحساب قبل فتح البوابة

const PORTALS = {
    gate: { label: 'بوابة الدخول', page: 'gate-entry.html' },
    registration: { label: 'بوابة التسجيل', page: 'face-registration-new.html' }
};

function getPortalSessionUser() {
    const raw = localStorage.getItem('currentUser');
    if (!raw) return null;
    try {
        return JSON.parse(raw);
    } catch (e) {
        localStorage.removeItem('currentUser');
        return null;
    }
}

// تسجيل الطالب/المدرس/الموظف لوجهه بنفسه: الرابط يحمل نوع ومعرّف نفس الحساب
function isSelfRegistration(user) {
    const params = new URLSearchParams(window.location.search);
    const type = params.get('type');
    const id = parseInt(params.get('id'), 10);

    if (!type || !id) return false;
    return user.user_type === type && user.id === id;
}

// يُستدعى من <head> قبل تنفيذ أي كود آخر في الصفحة
function requirePortalAccess(portalKey, options) {
    const allowSelfRegistration = !!(options && options.allowSelfRegistration);
    const user = getPortalSessionUser();

    if (!user) {
        window.location.replace('../HTML/login.html?next=' + portalKey);
        return false;
    }

    const isAdmin = user.user_type === 'admin' || user.user_type === 'super_admin' || user.is_superuser;
    const isPortalOperator = user.user_type === portalKey || isAdmin;
    if (!isPortalOperator && !(allowSelfRegistration && isSelfRegistration(user))) {
        window.location.replace('../HTML/login.html?denied=' + portalKey);
        return false;
    }

    if (isPortalOperator) {
        document.addEventListener('DOMContentLoaded', function() {
            showPortalSessionBar(user, PORTALS[portalKey]);
        });
    }
    return true;
}

function showPortalSessionBar(user, portal) {
    const bar = document.createElement('div');
    bar.className = 'portal-session-bar';
    const portalSpan = document.createElement('span');
    portalSpan.className = 'portal-session-portal';
    portalSpan.textContent = portal.label;
    const userSpan = document.createElement('span');
    userSpan.className = 'portal-session-user';
    userSpan.textContent = user.name || user.username || '';
    const btn = document.createElement('button');
    btn.className = 'logout-btn';
    btn.textContent = 'تسجيل الخروج';
    btn.onclick = portalLogout;
    bar.append(portalSpan, userSpan, btn);
    document.body.appendChild(bar);
}

async function portalLogout() {
    // صفحات البوابات لا تحمّل api-client.js — نسجّل الخروج يدوياً:
    // إبطال الـrefresh token في الخادم ثم مسح كل مفاتيح الجلسة.
    // سابقاً كان يُحذف currentUser فقط فتبقى accessToken/refreshToken صالحة!
    const refresh = localStorage.getItem('refreshToken');
    const apiUrl = (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
        ? 'http://localhost:8000'
        : window.location.origin;
    if (refresh) {
        try {
            await fetch(`${apiUrl}/api/auth/logout/`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ refresh })
            });
        } catch (e) {
            // بدون اتصال — نمسح محلياً على أي حال
        }
    }
    localStorage.removeItem('accessToken');
    localStorage.removeItem('refreshToken');
    localStorage.removeItem('currentUser');
    window.location.href = '../HTML/login.html';
}
