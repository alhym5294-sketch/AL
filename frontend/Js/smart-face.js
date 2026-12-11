// Smart Face Client — الواجهة الذكية للتعرف على الوجه
// كل المعالجة (كشف + تضمين + مطابقة) تتم على الخادم عبر InsightFace buffalo_s.
// المتصفح يرسل إطار JPEG فقط — لا حساب للقوالب البيومترية هنا إطلاقاً.

const smartFace = {
    apiUrl: FACE_CONFIG.STORAGE.API_URL,
    maxFrameWidth: 640,
    jpegQuality: 0.85,

    authHeaders() {
        const headers = {};
        const token = localStorage.getItem('accessToken');
        if (token) headers['Authorization'] = `Bearer ${token}`;
        return headers;
    },

    // تحويل video/canvas إلى Blob بصيغة JPEG مع تصغير الأبعاد
    frameToBlob(source) {
        return new Promise((resolve) => {
            const videoWidth = source.videoWidth || source.width || FACE_CONFIG.FRAME.WIDTH;
            const videoHeight = source.videoHeight || source.height || FACE_CONFIG.FRAME.HEIGHT;
            const scale = Math.min(1, this.maxFrameWidth / videoWidth);
            const w = Math.round(videoWidth * scale);
            const h = Math.round(videoHeight * scale);

            const canvas = document.createElement('canvas');
            canvas.width = w;
            canvas.height = h;
            canvas.getContext('2d').drawImage(source, 0, 0, w, h);
            canvas.toBlob((blob) => resolve(blob), 'image/jpeg', this.jpegQuality);
        });
    },

    async postImage(endpoint, fields) {
        const blob = await this.frameToBlob(fields.source);
        if (!blob) return { success: false, face_detected: false, reason: 'تعذّر التقاط إطار' };

        const form = new FormData();
        form.append('image', blob, 'frame.jpg');
        for (const [key, value] of Object.entries(fields)) {
            if (key !== 'source' && value !== undefined && value !== null) {
                form.append(key, value);
            }
        }

        try {
            const response = await fetch(`${this.apiUrl}${endpoint}`, {
                method: 'POST',
                headers: this.authHeaders(),
                body: form
            });
            const result = await response.json().catch(() => ({}));
            if (response.status === 401 || response.status === 403) {
                return { matched: false, denied: true, reason: 'غير مخوّل — تحقق من جلسة الدخول.' };
            }
            return result;
        } catch (error) {
            return { matched: false, networkError: true, reason: 'انقطاع الاتصال بالخادم' };
        }
    },

    // تحليل إطار واحد: كشف + تضمين + وضعية + جودة (لتسجيل الوجه)
    // extra: حقول إضافية مثل eyes=1 لطلب معالم العينين (تحدي الرمش — أبطأ)
    analyzeFrame(source, extra = {}) {
        return this.postImage('/api/face/embed/', { source, ...extra });
    },

    // تسجيل حضور عبر البوابة — الخادم يحلّل الصورة ويطابق ويسجّل في طلب واحد
    // (شرطة مائلة أخيرة إلزامية: Django APPEND_SLASH يكسر POST بدونها)
    checkin(source, scheduleId) {
        return this.postImage('/api/attendance/face-checkin/', {
            source,
            schedule: scheduleId,
            location: 'البوابة الرئيسية'
        });
    },

    // عملية دخول/خروج عبر البوابة
    gateOperation(source, mode) {
        return this.postImage('/api/attendance/gate-operation/', {
            source,
            operation: mode,
            location: 'البوابة الرئيسية'
        });
    },

    // نفس بوابة الجودة المستخدمة في نقاط البوابة — إطار مهتز/خافت لا يُطابَق
    _qualityRejected(analysis, fallbackKey) {
        const quality = analysis.quality || {};
        if (quality.valid === false) {
            return {
                [fallbackKey]: false,
                reason: quality.reason || 'جودة الصورة منخفضة — إضاءة أو وضوح غير كافٍ'
            };
        }
        return null;
    },

    // تحليل إطار ثم مطابقة 1:1 مع شخص محدد (تحقق المدرس/الموظف من هويته)
    async verify(personId, source) {
        const analysis = await this.analyzeFrame(source);
        if (!analysis.face_detected) {
            return { verified: false, reason: analysis.reason || 'لم يتم اكتشاف وجه' };
        }
        const rejected = this._qualityRejected(analysis, 'verified');
        if (rejected) return rejected;
        try {
            const response = await fetch(`${this.apiUrl}/api/face-recognition/verify/`, {
                method: 'POST',
                headers: { ...this.authHeaders(), 'Content-Type': 'application/json' },
                body: JSON.stringify({ person: personId, embedding: analysis.embedding })
            });
            return await response.json();
        } catch (error) {
            return { verified: false, networkError: true, reason: 'انقطاع الاتصال بالخادم' };
        }
    },

    // تحليل إطار ثم مطابقة 1:N (تعرّف على أي شخص مسجل — حضور الطلاب)
    async recognize(source) {
        const analysis = await this.analyzeFrame(source);
        if (!analysis.face_detected) {
            return { matched: false, reason: analysis.reason || 'لم يتم اكتشاف وجه' };
        }
        const rejected = this._qualityRejected(analysis, 'matched');
        if (rejected) return rejected;
        try {
            const response = await fetch(`${this.apiUrl}/api/face-recognition/recognize/`, {
                method: 'POST',
                headers: { ...this.authHeaders(), 'Content-Type': 'application/json' },
                body: JSON.stringify({ embedding: analysis.embedding })
            });
            return await response.json();
        } catch (error) {
            return { matched: false, networkError: true, reason: 'انقطاع الاتصال بالخادم' };
        }
    },

    // تشخيص حالة الخادم/النموذج
    async health() {
        try {
            const response = await fetch(`${this.apiUrl}/api/health/`);
            return response.ok;
        } catch (e) {
            return false;
        }
    }
};
