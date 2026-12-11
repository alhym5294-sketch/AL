// Face Registration System — النموذج الذكي (InsightFace buffalo_s على الخادم)
// تسجيل تلقائي لعدد كبير من العينات من زوايا مختلفة.
// المتصفح يرسل إطارات فقط؛ الكشف والتضمين وتقييم الجودة كلها على الخادم.

let videoStream = null;
let targetPerson = null;
let isRegistering = false;
let registrationInterval = null;
let processing = false;          // طلب واحد في كل لحظة — الاستدلال على الخادم بطيء نسبياً
let serverReady = false;         // أول استجابة تعني أن النموذج حُمّل
let currentPoseIndex = 0;
let poses = [];
let acceptedCount = 0;
let rejectedCount = 0;
let blinkChallengePassed = false;

// حالة التسجيل المحلية — لا نخزن قوالب في المتصفح، فقط للعرض ولمقارنة التكرار
let collectedSamples = [];       // {embedding, pose, quality}
let poseCounts = {};
let lastAnalysis = null;

const MODEL_NAME = 'insightface-buffalo_s';
const DUPLICATE_COSINE = 0.98;   // إطاران متتاليان لنفس الوضعية متطابقان تقريباً

function cosineSimilarity(a, b) {
    if (!a || !b || a.length !== b.length) return 0;
    let dot = 0, na = 0, nb = 0;
    for (let i = 0; i < a.length; i++) {
        dot += a[i] * b[i];
        na += a[i] * a[i];
        nb += b[i] * b[i];
    }
    return dot / (Math.sqrt(na) * Math.sqrt(nb) || 1);
}

function isDuplicateEmbedding(embedding) {
    return collectedSamples.some(s => cosineSimilarity(embedding, s.embedding) >= DUPLICATE_COSINE);
}

function totalCollected() {
    return collectedSamples.length;
}

function poseTarget(pose) {
    return FACE_CONFIG.REGISTRATION.POSES[pose] || 0;
}

// Initialize
document.addEventListener('DOMContentLoaded', async function() {
    // Initialize poses from config
    poses = Object.keys(FACE_CONFIG.REGISTRATION.POSES).filter(pose => FACE_CONFIG.REGISTRATION.POSES[pose] > 0);

    // Check URL parameters first
    const urlParams = new URLSearchParams(window.location.search);
    const type = urlParams.get('type');
    const id = urlParams.get('id');

    if (type && id) {
        targetPerson = { type: type, id: parseInt(id) };
    } else {
        const targetData = localStorage.getItem('faceRegistrationTarget');
        if (!targetData) {
            showPersonPicker();
            return;
        }
        targetPerson = JSON.parse(targetData);
    }

    loadPersonInfo();
    startCamera();
});

// بوابة التسجيل تُفتح بلا شخص محدّد — نعرض شاشة اختيار بدل القفز إلى صفحة الدخول
const PICKER_TYPES = [
    { key: 'student', label: 'طالب' },
    { key: 'teacher', label: 'مدرس' },
    { key: 'administrative', label: 'موظف إداري' },
    { key: 'security', label: 'موظف أمني' },
    { key: 'service', label: 'موظف خدمة' }
];

// قائمة الأشخاص من خادم Django (المصدر الوحيد للهويات) — معرّف User.pk
// هو ما يُرسل للسيرفر عند الحفظ، لا معرّفات localStorage القديمة.
async function djangoPeople(userType) {
    const response = await fetch(
        `${FACE_CONFIG.STORAGE.API_URL}/api/users/?user_type=${userType}`,
        { headers: smartFace.authHeaders() });
    if (!response.ok) {
        throw new Error(response.status === 401 || response.status === 403
            ? 'هذه البوابة تتطلب حساب مشرف أو قسم التسجيل'
            : 'تعذّر جلب قائمة الأشخاص من الخادم');
    }
    const data = await response.json();
    return (data.results || data).map(u => ({ id: u.id, name: u.name, idNumber: u.code }));
}

function showPersonPicker() {
    const container = document.querySelector('.face-registration-container');
    container.style.display = 'none';

    const picker = document.createElement('div');
    picker.className = 'person-picker';
    picker.innerHTML = `
        <h1>بوابة التسجيل</h1>
        <p class="person-picker-hint">اختر الشخص الذي تريد تسجيل وجهه للبدء.</p>
        <div class="form-group">
            <label for="pickerType">نوع الشخص</label>
            <select id="pickerType"></select>
        </div>
        <div class="form-group">
            <label for="pickerPerson">الاسم</label>
            <select id="pickerPerson"></select>
        </div>
        <p id="pickerError" style="color:#f87171; display:none;"></p>
        <button class="btn-primary" onclick="startPickerRegistration()">بدء تسجيل الوجه</button>
    `;
    container.parentNode.appendChild(picker);

    const typeSelect = picker.querySelector('#pickerType');
    typeSelect.innerHTML = PICKER_TYPES
        .map(t => `<option value="${t.key}">${t.label}</option>`).join('');
    typeSelect.addEventListener('change', fillPickerPeople);

    fillPickerPeople();
}

async function fillPickerPeople() {
    const group = document.getElementById('pickerType').value;
    const personSelect = document.getElementById('pickerPerson');
    const errorBox = document.getElementById('pickerError');
    try {
        const people = await djangoPeople(group);
        errorBox.style.display = 'none';
        const esc = (t) => { const d = document.createElement('div'); d.textContent = String(t ?? ''); return d.innerHTML; };
        personSelect.innerHTML = people.length
            ? people.map(p => `<option value="${p.id}">${esc(p.name)}${p.idNumber ? ' — ' + esc(p.idNumber) : ''}</option>`).join('')
            : '<option value="">لا يوجد مسجلون في هذه الفئة</option>';
    } catch (error) {
        errorBox.textContent = error.message;
        errorBox.style.display = 'block';
        personSelect.innerHTML = '<option value="">— تعذّر التحميل —</option>';
    }
}

function startPickerRegistration() {
    const type = document.getElementById('pickerType').value;
    const id = document.getElementById('pickerPerson').value;

    if (!id) {
        alert('اختر شخصًا أولًا.');
        return;
    }
    window.location.href = `face-registration-new.html?type=${type}&id=${id}`;
}

async function loadPersonInfo() {
    try {
        const response = await fetch(
            `${FACE_CONFIG.STORAGE.API_URL}/api/users/${targetPerson.id}/`,
            { headers: smartFace.authHeaders() });
        if (!response.ok) throw new Error(String(response.status));
        const person = await response.json();
        document.getElementById('personName').textContent =
            `تسجيل وجه: ${person.name}${person.code ? ' — ' + person.code : ''}`;
    } catch (error) {
        document.getElementById('personName').textContent = 'تعذّر التحقق من بيانات الشخص من الخادم';
        updateMessage('لا يمكن بدء التسجيل قبل تحميل هوية الشخص من الخادم', 'error');
        document.getElementById('startBtn').disabled = true;
    }
}

async function startCamera() {
    try {
        const stream = await navigator.mediaDevices.getUserMedia({
            video: {
                width: { ideal: 640 },
                height: { ideal: 480 }
            }
        });
        videoStream = stream;
        const video = document.getElementById('videoElement');
        video.srcObject = stream;
        await video.play();
        updateMessage('الكاميرا تعمل بنجاح — اضغط "بدء تسجيل الوجه"', 'info');
    } catch (error) {
        console.error('Error accessing camera:', error);
        updateMessage('فشل في الوصول للكاميرا', 'error');
    }
}

async function startRegistration() {
    // إعادة تعيين الحالة
    collectedSamples = [];
    poseCounts = {};
    lastAnalysis = null;
    serverReady = false;
    acceptedCount = 0;
    rejectedCount = 0;
    currentPoseIndex = 0;
    blinkChallengePassed = false;

    // تحديث الواجهة
    isRegistering = true;
    document.getElementById('startBtn').style.display = 'none';
    document.getElementById('stopBtn').style.display = 'inline-block';
    document.getElementById('saveBtn').style.display = 'none';

    updateStats();
    updatePoseChecklist();
    updateMessage('بدء التسجيل التلقائي — جارٍ تهيئة النموذج الذكي على الخادم...', 'info');

    // بدء التقاط تلقائي — وتيرة محسوبة على استجابة الخادم
    registrationInterval = setInterval(captureLoop, 800);
}

// هل الوضعية المكتشفة تحقق الهدف الحالي؟ (نفس منطق النسخة السابقة)
function poseMatchesTarget(detectedPose, targetPose) {
    if (detectedPose === targetPose) return true;
    if (targetPose === 'right_15') {
        return !['front', 'left_15', 'left_30'].includes(detectedPose);
    }
    if (targetPose === 'right_30') {
        return !['front', 'right_15', 'left_15', 'left_30'].includes(detectedPose);
    }
    if (targetPose === 'left_15') {
        return !['front', 'right_15', 'right_30'].includes(detectedPose);
    }
    if (targetPose === 'left_30') {
        return !['front', 'left_15', 'right_15', 'right_30'].includes(detectedPose);
    }
    return false;
}

async function captureLoop() {
    if (!isRegistering || processing) return;
    processing = true;

    const video = document.getElementById('videoElement');
    const currentPose = poses[currentPoseIndex];

    try {
        // تحديث التعليمات الحالية
        if (currentPose) {
            document.getElementById('currentPose').textContent = poseInstruction(currentPose);
        }

        // إرسال الإطار إلى النموذج الذكي على الخادم
        const result = await smartFace.analyzeFrame(video);
        lastAnalysis = result;
        serverReady = true;

        // تحديث الإرشاد المرئي من تحليل الخادم
        updateFaceGuidance(result, currentPose);

        if (!result.face_detected) {
            rejectedCount++;
            updateStats();
            updateMessage(result.reason || 'لم يتم اكتشاف وجه', 'info');
            return;
        }

        const quality = result.quality || {};
        updateQualityBar(quality.score || 0);

        if (quality.valid === false) {
            rejectedCount++;
            updateStats();
            updateMessage(quality.reason || 'جودة الصورة منخفضة', 'error');
            return;
        }

        const detectedPose = result.pose || 'unknown';
        const instruction = poseInstruction(currentPose);

        if (!poseMatchesTarget(detectedPose, currentPose)) {
            rejectedCount++;
            updateStats();
            updateMessage(`حرّك رأسك: ${instruction} (الوضعية الحالية: ${poseLabel(detectedPose)})`, 'error');
            return;
        }

        // رفض التكرار — نفس الإطار تقريباً لا يضيف معلومة جديدة
        if (result.embedding && isDuplicateEmbedding(result.embedding)) {
            rejectedCount++;
            updateStats();
            updateMessage('إطار مكرر — ثبّت وضعيتك ثم غيّرها قليلاً', 'info');
            return;
        }

        // قبول العينة — العدّ يتبع الوضعية المطلوبة لا المكتشفة بالضبط
        // (right_30 مقبولة كعينة right_15 مثلاً)
        collectedSamples.push({
            embedding: result.embedding,
            pose: detectedPose,
            quality: quality.score
        });
        poseCounts[currentPose] = (poseCounts[currentPose] || 0) + 1;
        acceptedCount++;
        updateStats();
        updatePoseChecklist();
        updateMessage(`تم التقاط عينة ${acceptedCount}/${FACE_CONFIG.REGISTRATION.TARGET_SAMPLES} — النموذج: ${result.model || MODEL_NAME}`, 'success');

        // هل اكتمل عدد الوضعية الحالية؟
        const targetCount = poseTarget(currentPose);
        if ((poseCounts[currentPose] || 0) >= targetCount) {
            currentPoseIndex++;
            if (currentPoseIndex >= poses.length) {
                await completeRegistration();
            }
        }
    } catch (error) {
        console.error('capture error:', error);
        rejectedCount++;
        updateStats();
        updateMessage('خطأ في الاتصال بالخادم — تحقق من تشغيل الباكند', 'error');
    } finally {
        processing = false;
    }
}

function poseInstruction(pose) {
    const instructions = {
        'front': 'انظر مباشرة إلى الكاميرا',
        'right_15': 'حرّك رأسك قليلاً إلى اليمين',
        'right_30': 'حرّك رأسك أكثر إلى اليمين',
        'left_15': 'حرّك رأسك قليلاً إلى اليسار',
        'left_30': 'حرّك رأسك أكثر إلى اليسار',
        'up': 'انظر إلى الأعلى',
        'down': 'انظر إلى الأسفل',
        'unknown': 'ثبّت وجهك أمام الكاميرا'
    };
    return instructions[pose] || 'انظر مباشرة إلى الكاميرا';
}

function poseLabel(pose) {
    const labels = {
        'front': 'أمام', 'right_15': 'يمين 15°', 'right_30': 'يمين 30°',
        'left_15': 'يسار 15°', 'left_30': 'يسار 30°', 'up': 'أعلى',
        'down': 'أسفل', 'unknown': 'غير محدد'
    };
    return labels[pose] || pose;
}

// تحديث إطار الوجه والإرشادات من ناتج تحليل الخادم
function updateFaceGuidance(result, targetPose) {
    const faceFrame = document.getElementById('faceFrame');
    const guidanceOverlay = document.getElementById('guidanceOverlay');
    const guidanceText = document.getElementById('guidanceText');

    faceFrame.className = 'face-frame';
    guidanceOverlay.style.display = 'none';

    if (!result.face_detected) {
        faceFrame.classList.add('invalid');
        updateGuidanceOverlay('لم يتم اكتشاف وجه - تأكد من وجودك أمام الكاميرا');
        return;
    }

    const quality = result.quality || {};
    const relW = quality.relative_width || 0;

    // حجم الوجه — الحدود نسبية حتى تعمل مع أي دقة إرسال
    if (relW < 0.16) {
        faceFrame.classList.add('too-far');
        updateGuidanceOverlay('اقترب من الكاميرا - الوجه بعيد جداً');
        return;
    }
    if (relW > 0.62) {
        faceFrame.classList.add('too-close');
        updateGuidanceOverlay('ابتعد قليلاً - الوجه قريب جداً');
        return;
    }

    // التمركز — إحداثيات bbox من الخادم (نسبة لإطار 640px)
    const bbox = result.bbox || {};
    if (bbox.x !== undefined) {
        const frameW = 640; // الإطار المُرسل دائماً ≤640px عرضاً
        const centerFrac = (bbox.x + bbox.w / 2) / frameW;
        if (centerFrac < 0.38 || centerFrac > 0.62) {
            if (centerFrac < 0.5) {
                faceFrame.classList.add('move-right');
                updateGuidanceOverlay('حرّك وجهك قليلاً إلى اليمين لتكون في المنتصف');
            } else {
                faceFrame.classList.add('move-left');
                updateGuidanceOverlay('حرّك وجهك قليلاً إلى اليسار لتكون في المنتصف');
            }
            return;
        }
    }

    // الوضعية المطلوبة
    const detectedPose = result.pose || 'unknown';
    const instruction = poseInstruction(targetPose);

    if (targetPose === 'front' && detectedPose !== 'front') {
        updateGuidanceOverlay('انظر مباشرة إلى الكاميرا');
        return;
    }
    if (targetPose === 'right_15' && ['front', 'left_15', 'left_30'].includes(detectedPose)) {
        updateGuidanceOverlay('حرّك رأسك قليلاً إلى اليمين');
        return;
    }
    if (targetPose === 'right_30' && ['front', 'right_15', 'left_15', 'left_30'].includes(detectedPose)) {
        updateGuidanceOverlay('حرّك رأسك أكثر إلى اليمين');
        return;
    }
    if (targetPose === 'left_15' && ['front', 'right_15', 'right_30'].includes(detectedPose)) {
        updateGuidanceOverlay('حرّك رأسك قليلاً إلى اليسار');
        return;
    }
    if (targetPose === 'left_30' && ['front', 'left_15', 'right_15', 'right_30'].includes(detectedPose)) {
        updateGuidanceOverlay('حرّك رأسك أكثر إلى اليسار');
        return;
    }
    if (targetPose === 'up' && detectedPose !== 'up') {
        updateGuidanceOverlay('انظر إلى الأعلى');
        return;
    }
    if (targetPose === 'down' && detectedPose !== 'down') {
        updateGuidanceOverlay('انظر إلى الأسفل');
        return;
    }

    // الوجه في الوضع الصحيح
    faceFrame.classList.add('valid');
    updateGuidanceOverlay(instruction, true);
}

// تحديث طبقة التوجيه
function updateGuidanceOverlay(text, isPositive = false) {
    const guidanceOverlay = document.getElementById('guidanceOverlay');
    const guidanceText = document.getElementById('guidanceText');

    guidanceOverlay.style.display = 'block';
    guidanceText.textContent = text;

    if (isPositive) {
        guidanceOverlay.style.background = 'rgba(0, 255, 0, 0.7)';
    } else {
        guidanceOverlay.style.background = 'rgba(255, 0, 0, 0.7)';
    }
}

async function completeRegistration() {
    stopRegistration();

    const totalSamples = totalCollected();

    if (totalSamples < FACE_CONFIG.REGISTRATION.TARGET_SAMPLES * 0.5) {
        updateMessage(`عدد العينات أقل من النصف المطلوب (${totalSamples}/${FACE_CONFIG.REGISTRATION.TARGET_SAMPLES})`, 'error');
        document.getElementById('startBtn').style.display = 'inline-block';
        document.getElementById('startBtn').disabled = false;
        return;
    }

    // تحدي الرمش — عينا الشخص تُحسبان من معالم 68 نقطة التي يعيدها الخادم
    if (FACE_CONFIG.LIVENESS.ENABLED && FACE_CONFIG.LIVENESS.BLINK_CHALLENGE) {
        await performBlinkChallenge();
    } else {
        showSaveButton();
    }
}

// EAR (Eye Aspect Ratio) من 6 نقاط لكل عين — مؤشر الرمش القياسي
function eyeAspectRatio(points) {
    if (!points || points.length < 6) return null;
    const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
    const vertical = dist(points[1], points[5]) + dist(points[2], points[4]);
    const horizontal = 2 * dist(points[0], points[3]);
    return horizontal > 0 ? vertical / horizontal : null;
}

async function performBlinkChallenge() {
    document.getElementById('livenessChallenge').classList.add('active');
    updateMessage('تحدي التحقق الحيوي - رمش عينيك', 'info');

    let blinkDetected = false;
    let eyesWereOpen = false;
    let closedFrames = 0;
    let attempts = 0;
    const maxAttempts = 30; // ~15 ثانية بإيقاع 500ms
    const EAR_OPEN = 0.22;
    const EAR_CLOSED = 0.16;

    const video = document.getElementById('videoElement');
    let blinkInFlight = false; // تحليل المعالم ~1.4s على الخادم — بلا حارس تتراكم الطلبات
    const blinkInterval = setInterval(async () => {
        attempts++;
        if (blinkInFlight) return;
        blinkInFlight = true;
        try {
            const result = await smartFace.analyzeFrame(video, { eyes: 1 });
            const eyes = result && result.eyes;
            if (!eyes) {
                document.getElementById('blinkStatus').textContent = 'في انتظار وجه واضح...';
                return;
            }
            const earL = eyeAspectRatio(eyes.left);
            const earR = eyeAspectRatio(eyes.right);
            if (earL === null || earR === null) return;
            const ear = (earL + earR) / 2;

            if (ear > EAR_OPEN) {
                eyesWereOpen = true;
                closedFrames = 0;
            } else if (eyesWereOpen && ear < EAR_CLOSED) {
                closedFrames++;
                if (closedFrames >= 2) {
                    // أغمض ثم فتح = رمشة مكتملة
                    blinkDetected = true;
                }
            }

            if (blinkDetected) {
                clearInterval(blinkInterval);
                document.getElementById('blinkStatus').textContent = '✓ تم اكتشاف الرمش';
                setTimeout(() => {
                    document.getElementById('livenessChallenge').classList.remove('active');
                    blinkChallengePassed = true;
                    showSaveButton();
                }, 1000);
            } else if (attempts >= maxAttempts) {
                clearInterval(blinkInterval);
                document.getElementById('blinkStatus').textContent = '✗ لم يتم اكتشاف الرمش';
                setTimeout(() => {
                    document.getElementById('livenessChallenge').classList.remove('active');
                    blinkChallengePassed = false;
                    updateMessage('فشل تحدي الرمش - لا يمكن الحفظ. حاول مرة أخرى.', 'error');
                }, 1000);
            } else {
                document.getElementById('blinkStatus').textContent = `في انتظار الرمش... (${attempts}/${maxAttempts})`;
            }
        } catch (e) {
            // تجاهل أخطاء عابرة أثناء التحدي
        } finally {
            blinkInFlight = false;
        }
    }, 500);
}

function showSaveButton() {
    // Only show save button if blink challenge passed (when enabled)
    if (FACE_CONFIG.LIVENESS.ENABLED && FACE_CONFIG.LIVENESS.BLINK_CHALLENGE && !blinkChallengePassed) {
        updateMessage('يجب اجتياز تحدي الرمش قبل الحفظ', 'error');
        return;
    }

    document.getElementById('saveBtn').style.display = 'inline-block';
    updateMessage(`اكتمل التسجيل: ${totalCollected()} عينة — اضغط حفظ`, 'success');
}

function stopRegistration() {
    isRegistering = false;
    if (registrationInterval) {
        clearInterval(registrationInterval);
        registrationInterval = null;
    }
    document.getElementById('startBtn').style.display = 'inline-block';
    document.getElementById('startBtn').disabled = false;
    document.getElementById('stopBtn').style.display = 'none';
}

function saveFaceData() {
    const totalSamples = totalCollected();

    if (totalSamples < FACE_CONFIG.REGISTRATION.TARGET_SAMPLES * 0.5) {
        alert(`عدد العينات قليل جداً (${totalSamples}). يفضل إعادة التسجيل.`);
        return;
    }

    updateMessage('جاري حفظ البيانات...', 'info');
    document.getElementById('saveBtn').disabled = true;

    // بيانات الوجه بالنموذج الذكي — تضمينات 512-بُعد من InsightFace
    const newFaceData = {
        version: 2,
        model: MODEL_NAME,
        samples: collectedSamples
    };

    // حفظ في MySQL — الخادم هو مصدر الحقيقة الوحيد
    faceStorage.saveFaceData(targetPerson.type, targetPerson.id, newFaceData)
        .then(result => {
            if (result.success) {
                const samplesCount = result.samples_count || newFaceData.samples.length;

                updateMessage(`✅ تم حفظ ${samplesCount} عينة بنموذج InsightFace بنجاح!`, 'success');

                console.log('✅ Face data saved successfully:', {
                    personId: targetPerson.id,
                    personType: targetPerson.type,
                    samples: samplesCount,
                    version: newFaceData.version,
                    model: newFaceData.model
                });

                // القوالب البيومترية تُحفظ عند الخادم فقط — لا نسخ محلية

                // التوجيه للصفحة المناسبة
                setTimeout(() => {
                    stopCamera();
                    localStorage.removeItem('faceRegistrationTarget');

                    const operatorPage = portalOperatorRedirect();
                    if (operatorPage) {
                        window.location.href = operatorPage;
                    } else if (targetPerson.type === 'student') {
                        window.location.href = 'student-dashboard.html';
                    } else if (targetPerson.type === 'teacher') {
                        window.location.href = 'teacher-dashboard.html';
                    } else {
                        window.location.href = 'staff-dashboard.html';
                    }
                }, 2000);
            } else {
                updateMessage('❌ فشل في الحفظ: ' + (result.error || 'Unknown error'), 'error');
                document.getElementById('saveBtn').disabled = false;
            }
        })
        .catch(error => {
            console.error('Error saving face data:', error);
            updateMessage('❌ خطأ في حفظ البيانات: ' + error.message, 'error');
            document.getElementById('saveBtn').disabled = false;
        });
}

function updateStats() {
    const total = totalCollected();
    document.getElementById('totalSamples').textContent = total;
    document.getElementById('acceptedSamples').textContent = acceptedCount;
    document.getElementById('rejectedSamples').textContent = rejectedCount;

    const progress = (total / FACE_CONFIG.REGISTRATION.TARGET_SAMPLES) * 100;
    document.getElementById('progressFill').style.width = `${Math.min(progress, 100)}%`;
}

function updateQualityBar(score) {
    const percentage = Math.round((score || 0) * 100);
    document.getElementById('qualityFill').style.width = `${percentage}%`;
    document.getElementById('qualityValue').textContent = `${percentage}%`;

    if (score >= 0.8) {
        document.getElementById('qualityFill').style.background = '#00ff00';
    } else if (score >= 0.6) {
        document.getElementById('qualityFill').style.background = '#ffff00';
    } else {
        document.getElementById('qualityFill').style.background = '#ff0000';
    }
}

function updatePoseChecklist() {
    const items = document.querySelectorAll('.pose-item');
    items.forEach(item => {
        const pose = item.getAttribute('data-pose');
        const count = poseCounts[pose] || 0;
        const target = FACE_CONFIG.REGISTRATION.POSES[pose] || 0;
        const currentPose = poses[currentPoseIndex];

        item.classList.remove('pending', 'completed', 'current');
        if (pose === currentPose) {
            item.classList.add('current');
        } else if (target > 0 && count >= target) {
            item.classList.add('completed');
        } else {
            item.classList.add('pending');
        }
    });
}

function updateMessage(message, type) {
    const messageBox = document.getElementById('messageBox');
    messageBox.textContent = message;
    messageBox.className = `message-box ${type}`;
}

function stopCamera() {
    if (videoStream) {
        videoStream.getTracks().forEach(track => track.stop());
        videoStream = null;
    }
}

function portalOperatorRedirect() {
    let operator = null;
    try {
        operator = JSON.parse(localStorage.getItem('currentUser'));
    } catch (e) {
        return null;
    }
    if (!operator) return null;
    const operatorType = operator.user_type || operator.type;
    if (operatorType === 'registration') return 'face-registration-new.html';
    if (operatorType === 'admin' || operatorType === 'super_admin' || operator.is_superuser) return 'admin-dashboard.html';
    return null;
}

function goBack() {
    stopCamera();
    stopRegistration();
    localStorage.removeItem('faceRegistrationTarget');

    const operatorPage = portalOperatorRedirect();
    if (operatorPage) {
        window.location.href = operatorPage;
    } else if (targetPerson.type === 'student') {
        window.location.href = 'student-dashboard.html';
    } else if (targetPerson.type === 'teacher') {
        window.location.href = 'teacher-dashboard.html';
    } else {
        window.location.href = 'admin-dashboard.html';
    }
}

// Cleanup on page unload
window.addEventListener('beforeunload', function() {
    stopCamera();
    stopRegistration();
});
