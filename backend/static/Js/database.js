// Database compatibility layer
// Provides the legacy synchronous db.* API used by the dashboard pages,
// backed by the Django REST API (api-client.js) with an in-memory cache.
//
// Load order: api-client.js MUST be loaded before this file.

const DB_EXTRA_KEY = 'muq_db_extra';

const DAY_TO_API = {
    'الأحد': 'sunday', 'الاثنين': 'monday', 'الثلاثاء': 'tuesday',
    'الأربعاء': 'wednesday', 'الخميس': 'thursday', 'الجمعة': 'friday',
    'السبت': 'saturday',
    'sunday': 'sunday', 'monday': 'monday', 'tuesday': 'tuesday',
    'wednesday': 'wednesday', 'thursday': 'thursday', 'friday': 'friday',
    'saturday': 'saturday'
};
const API_TO_DAY = {
    sunday: 'الأحد', monday: 'الاثنين', tuesday: 'الثلاثاء',
    wednesday: 'الأربعاء', thursday: 'الخميس', friday: 'الجمعة', saturday: 'السبت'
};
const STAFF_TYPES = ['administrative', 'security', 'service'];

class Database {
    constructor() {
        this.api = window.api || null;
        this._cache = { users: [], departments: [], stages: [], branches: [], schedule: [], attendance: [], faceProfiles: [] };
        this._idMap = {};           // tempId -> realId
        this._queue = Promise.resolve();
        try { this._extra = JSON.parse(localStorage.getItem(DB_EXTRA_KEY) || '{}'); }
        catch (e) { this._extra = {}; }
        this._loaded = false;
        this._loading = this.refresh();
    }

    // ---------- infra ----------

    get ready() { return this._loading; }

    _saveExtra() {
        try { localStorage.setItem(DB_EXTRA_KEY, JSON.stringify(this._extra)); } catch (e) {}
    }

    _extraFor(kind, id) {
        if (!this._extra[kind]) this._extra[kind] = {};
        if (!this._extra[kind][id]) this._extra[kind][id] = {};
        return this._extra[kind][id];
    }

    _persist(fn) {
        // Serialize writes so creates finish before dependent updates.
        this._queue = this._queue.then(() => this._loading).then(fn).catch(err => {
            console.error('db persist error:', err);
        });
        return this._queue;
    }

    _resolveId(id) {
        return this._idMap[id] !== undefined ? this._idMap[id] : id;
    }

    async refresh() {
        if (!this.api) { this._loaded = true; return; }
        try {
            const [users, departments, stages, branches, schedule, attendance, faceProfiles] = await Promise.all([
                this.api.getUsers(), this.api.getDepartments(), this.api.getStages(),
                this.api.getBranches(), this.api.getSchedule(), this.api.getAttendance(),
                this.api.getFaceProfiles()
            ]);
            const asArray = v => (Array.isArray(v) ? v : (v && Array.isArray(v.results) ? v.results : []));
            this._cache.users = asArray(users);
            this._cache.departments = asArray(departments);
            this._cache.stages = asArray(stages);
            this._cache.branches = asArray(branches);
            this._cache.schedule = asArray(schedule);
            this._cache.attendance = asArray(attendance);
            this._cache.faceProfiles = asArray(faceProfiles);
        } catch (e) {
            console.error('db refresh failed:', e);
        }
        this._loaded = true;
    }

    _branchName(id) {
        const b = this._cache.branches.find(x => x.id === id);
        return b ? b.name : '';
    }

    _faceDataFor(personId) {
        const p = this._cache.faceProfiles.find(f => f.person === personId);
        if (!p) return null;
        const n = p.sample_count || 0;
        return { images: new Array(n).fill({}), profileId: p.id, isVerified: p.is_verified };
    }

    // ---------- mapping: API -> legacy shapes ----------

    _mapUser(u) {
        const type = u.user_type || u.type || '';
        const extra = this._extraFor('users', u.id);
        const branchName = u.branch ? this._branchName(u.branch) : '';
        return {
            ...u,
            type,
            idNumber: u.code || extra.idNumber || '',
            departmentId: u.department || null,
            stageId: u.stage || null,
            branchId: u.branch || null,
            branch: branchName || extra.branchText || '',
            specialization: extra.specialization || u.subject || '',
            position: extra.position || '',
            department: u.department ? (this._cache.departments.find(d => d.id === u.department) || {}).name : (extra.departmentText || ''),
            stageName: u.stage ? (this._cache.stages.find(s => s.id === u.stage) || {}).name : '',
            faceData: this._faceDataFor(u.id),
            studentId: type === 'student' ? u.id : null,
            teacherId: type === 'teacher' ? u.id : null,
            staffId: STAFF_TYPES.includes(type) ? u.id : null,
            staffType: STAFF_TYPES.includes(type) ? type : null,
            isActive: u.is_active !== false
        };
    }

    _mapStage(s) {
        return { ...s, departmentId: s.department };
    }

    _mapBranch(b) {
        return { ...b, stageId: b.stage };
    }

    _mapDepartment(d) {
        return {
            ...d,
            stageIds: this._cache.stages.filter(s => s.department === d.id).map(s => s.id)
        };
    }

    _mapSchedule(s) {
        const extra = this._extraFor('schedule', s.id);
        return {
            ...s,
            day: API_TO_DAY[s.day] || s.day,
            apiDay: s.day,
            time: (s.time || '').substring(0, 5),
            teacherId: s.teacher,
            departmentId: s.department || null,
            stageId: s.stage || null,
            branchId: s.branch || null,
            branch: (s.branch ? this._branchName(s.branch) : '') || extra.branchText || '',
            teacherName: s.teacher_name || ''
        };
    }

    _mapAttendance(a) {
        const type = a.person_type || '';
        // API rows expose `schedule` (FK id); optimistic rows carry `scheduleId`
        const scheduleId = a.schedule !== undefined ? a.schedule : (a.scheduleId || null);
        return {
            ...a,
            personId: a.person,
            studentId: type === 'student' ? a.person : null,
            teacherId: type === 'teacher' ? a.person : null,
            staffId: STAFF_TYPES.includes(type) ? a.person : null,
            staffType: STAFF_TYPES.includes(type) ? type : null,
            scheduleId: scheduleId,
            type,
            time: (a.time || '').substring(0, 5),
            date: a.date
        };
    }

    // ---------- sync getters ----------

    getUsers() { return this._cache.users.map(u => this._mapUser(u)); }
    getStudents() { return this._cache.users.filter(u => (u.user_type || u.type) === 'student').map(u => this._mapUser(u)); }
    getTeachers() { return this._cache.users.filter(u => (u.user_type || u.type) === 'teacher').map(u => this._mapUser(u)); }
    getAdministrativeStaff() { return this._cache.users.filter(u => u.user_type === 'administrative').map(u => this._mapUser(u)); }
    getSecurityStaff() { return this._cache.users.filter(u => u.user_type === 'security').map(u => this._mapUser(u)); }
    getServiceStaff() { return this._cache.users.filter(u => u.user_type === 'service').map(u => this._mapUser(u)); }

    getStudentById(id) { return this.getStudents().find(s => s.id === id) || null; }
    getTeacherById(id) { return this.getTeachers().find(t => t.id === id) || null; }
    getStudentsByStageId(stageId) { return this.getStudents().filter(s => s.stageId === stageId); }

    getDepartments() { return this._cache.departments.map(d => this._mapDepartment(d)); }
    getDepartmentById(id) { return this.getDepartments().find(d => d.id === id) || null; }
    getDepartmentNameById(id) { const d = this.getDepartmentById(id); return d ? d.name : ''; }

    getStages() { return this._cache.stages.map(s => this._mapStage(s)); }
    getStageById(id) { return this.getStages().find(s => s.id === id) || null; }
    getStageNameById(id) { const s = this.getStageById(id); return s ? s.name : ''; }
    getStagesByDepartmentId(departmentId) { return this.getStages().filter(s => s.departmentId === departmentId || s.department === departmentId); }

    getBranches() { return this._cache.branches.map(b => this._mapBranch(b)); }
    getBranchById(id) { return this.getBranches().find(b => b.id === id) || null; }
    getBranchNameById(id) { const b = this.getBranchById(id); return b ? b.name : ''; }
    getBranchesByStageId(stageId) { return this.getBranches().filter(b => b.stageId === stageId || b.stage === stageId); }

    getSchedule() { return this._cache.schedule.map(s => this._mapSchedule(s)); }
    getAttendance() { return this._cache.attendance.map(a => this._mapAttendance(a)); }
    getStaffAttendanceByType(type) { return this.getAttendance().filter(a => a.type === type); }
    getStaffAttendanceByDate(date) { return this.getAttendance().filter(a => a.date === date); }

    getFaceProfiles() { return this._cache.faceProfiles; }

    // ---------- writes (fire-and-forget, optimistic cache update) ----------

    _tempId() { return -Date.now() - Math.floor(Math.random() * 1000); }

    _findUser(id) { return this._cache.users.find(u => u.id === id || this._resolveId(u.id) === id); }

    _userToApi(d, type) {
        const payload = {
            name: d.name,
            user_type: type || d.type || d.user_type,
            username: d.username,
            email: d.email || '',
            phone: d.phone || '',
            code: d.idNumber || d.code || '',
            subject: d.subject || d.position || '',
            department: d.departmentId || d.department || null,
            stage: d.stageId || d.stage || null,
            branch: null
        };
        if (d.password) payload.password = d.password;
        return payload;
    }

    _branchText(d) { return d.branch || d.branchText || ''; }

    _applyUserExtra(user, d) {
        const ex = this._extraFor('users', user.id);
        if (d.idNumber !== undefined) ex.idNumber = d.idNumber;
        if (d.specialization !== undefined) ex.specialization = d.specialization;
        if (d.position !== undefined) ex.position = d.position;
        const bt = this._branchText(d);
        if (bt) ex.branchText = bt;
        this._saveExtra();
    }

    _optimisticUser(d, type, tempId) {
        return {
            id: tempId, username: d.username || '', name: d.name || '',
            user_type: type, type, email: d.email || '', phone: d.phone || '',
            code: d.idNumber || '', department: d.departmentId || null,
            stage: d.stageId || null, branch: null,
            is_active: true, is_superuser: false,
            created_at: '', updated_at: ''
        };
    }

    _createUser(d, type) {
        const tempId = this._tempId();
        const optimistic = this._optimisticUser(d, type, tempId);
        this._cache.users.push(optimistic);
        this._applyUserExtra(optimistic, d);
        this._persist(async () => {
            const payload = this._userToApi(d, type);
            const created = await this.api.createUser(payload);
            if (created && created.id) {
                this._idMap[tempId] = created.id;
                const idx = this._cache.users.findIndex(u => u.id === tempId);
                if (idx !== -1) this._cache.users[idx] = created;
                // re-key extra storage
                const oldEx = this._extraFor('users', tempId);
                this._extraFor('users', created.id);
                Object.assign(this._extraFor('users', created.id), oldEx);
                delete this._extra.users[tempId];
                this._saveExtra();
                // resolve free-text branch into a real Branch record
                await this._syncBranchForUser(created.id, d);
                await this.refresh();
            }
        });
        return this._mapUser(optimistic);
    }

    async _syncBranchForUser(userId, d) {
        const text = this._branchText(d);
        const stageId = d.stageId || d.stage || null;
        if (!text) return;
        try {
            const branches = await this.api.getBranches();
            let branch = (branches || []).find(b => b.name === text && (!stageId || b.stage === stageId));
            if (!branch && stageId) {
                branch = await this.api.createBranch({ name: text, stage: stageId, description: '' });
            }
            if (branch && branch.id) {
                await this.api.updateUser(userId, { branch: branch.id });
            }
        } catch (e) { console.error('branch sync failed:', e); }
    }

    addStudent(d) { return this._createUser(d, 'student'); }
    addTeacher(d) { return this._createUser(d, 'teacher'); }
    addAdministrativeStaff(d) { return this._createStaff(d, 'administrative'); }
    addSecurityStaff(d) { return this._createStaff(d, 'security'); }
    addServiceStaff(d) { return this._createStaff(d, 'service'); }

    _createStaff(d, type) {
        const u = this._createUser(d, type);
        const ex = this._extraFor('users', this._resolveId(u.id));
        ex.departmentText = d.department || '';
        ex.position = d.position || '';
        this._saveExtra();
        return u;
    }

    addUser(accountData) {
        const linkedId = accountData.studentId || accountData.teacherId || accountData.staffId || null;
        if (linkedId) {
            // Unified model: the profile IS the account. Just sync credentials.
            const realId = this._resolveId(linkedId);
            const existing = this._findUser(realId);
            if (existing) {
                this._persist(async () => {
                    const payload = {};
                    if (accountData.username) payload.username = accountData.username;
                    if (accountData.password) payload.password = accountData.password;
                    if (accountData.name) payload.name = accountData.name;
                    if (Object.keys(payload).length) {
                        await this.api.updateUser(this._resolveId(existing.id), payload);
                        await this.refresh();
                    }
                });
                return this._mapUser(existing);
            }
        }
        // Portal accounts (gate / registration) and standalone accounts
        return this._createUser({
            name: accountData.name, username: accountData.username,
            password: accountData.password, email: accountData.email || ''
        }, accountData.type || 'gate');
    }

    updateUser(id, data) {
        const realId = this._resolveId(id);
        const idx = this._cache.users.findIndex(u => u.id === realId || u.id === id);
        if (idx !== -1) {
            const u = this._cache.users[idx];
            if (data.name !== undefined) u.name = data.name;
            if (data.username !== undefined) u.username = data.username;
            if (data.email !== undefined) u.email = data.email;
            if (data.phone !== undefined) u.phone = data.phone;
            if (data.user_type !== undefined) u.user_type = data.user_type;
            if (data.type !== undefined) u.user_type = data.type;
        }
        this._persist(async () => {
            const payload = {};
            ['name', 'username', 'email', 'phone', 'user_type', 'code', 'subject',
             'department', 'stage', 'branch', 'is_active'].forEach(k => {
                if (data[k] !== undefined) payload[k] = data[k];
            });
            if (data.type !== undefined && data.user_type === undefined) payload.user_type = data.type;
            if (data.password) payload.password = data.password;
            if (data.idNumber !== undefined) payload.code = data.idNumber;
            if (data.departmentId !== undefined) payload.department = data.departmentId;
            if (data.stageId !== undefined) payload.stage = data.stageId;
            if (Object.keys(payload).length) {
                await this.api.updateUser(realId, payload);
                await this.refresh();
            }
        });
        return true;
    }

    deleteUser(id) {
        const realId = this._resolveId(id);
        this._cache.users = this._cache.users.filter(u => u.id !== realId && u.id !== id);
        this._persist(async () => { await this.api.deleteUser(realId); await this.refresh(); });
        return true;
    }

    // Person updates (student / teacher / staff share the User record)
    _updatePerson(id, d) {
        const mapped = {
            name: d.name, email: d.email, phone: d.phone,
            code: d.idNumber !== undefined ? d.idNumber : d.code,
            subject: d.subject !== undefined ? d.subject : d.position,
            department: d.departmentId !== undefined ? d.departmentId : d.department,
            stage: d.stageId !== undefined ? d.stageId : d.stage,
            branch: d.branchId !== undefined ? d.branchId : null
        };
        Object.keys(mapped).forEach(k => { if (mapped[k] === undefined) delete mapped[k]; });
        if (d.password) mapped.password = d.password;
        if (d.username) mapped.username = d.username;
        return this.updateUser(id, mapped);
    }

    updateStudent(id, d) { this._applyUserExtra(this._findUser(this._resolveId(id)) || { id: this._resolveId(id) }, d); return this._updatePerson(id, d); }
    updateTeacher(id, d) { this._applyUserExtra(this._findUser(this._resolveId(id)) || { id: this._resolveId(id) }, d); return this._updatePerson(id, d); }
    updateAdministrativeStaff(id, d) { return this.updateStudent(id, d); }
    updateSecurityStaff(id, d) { return this.updateStudent(id, d); }
    updateServiceStaff(id, d) { return this.updateStudent(id, d); }

    deleteStudent(id) { return this.deleteUser(id); }
    deleteTeacher(id) { return this.deleteUser(id); }
    deleteAdministrativeStaff(id) { return this.deleteUser(id); }
    deleteSecurityStaff(id) { return this.deleteUser(id); }
    deleteServiceStaff(id) { return this.deleteUser(id); }

    // Departments / Stages / Branches
    addDepartment(d) {
        const tempId = this._tempId();
        this._cache.departments.push({ id: tempId, name: d.name, description: d.description || '', created_at: '', updated_at: '' });
        this._persist(async () => {
            const created = await this.api.createDepartment({ name: d.name, description: d.description || '' });
            if (created && created.id) {
                this._idMap[tempId] = created.id;
                const idx = this._cache.departments.findIndex(x => x.id === tempId);
                if (idx !== -1) this._cache.departments[idx] = created;
                await this.refresh();
            }
        });
        return this._mapDepartment(this._cache.departments.find(x => x.id === tempId));
    }

    updateDepartment(id, d) {
        const realId = this._resolveId(id);
        const dep = this._cache.departments.find(x => x.id === realId || x.id === id);
        if (dep) { if (d.name !== undefined) dep.name = d.name; if (d.description !== undefined) dep.description = d.description; }
        this._persist(async () => {
            const payload = {};
            if (d.name !== undefined) payload.name = d.name;
            if (d.description !== undefined) payload.description = d.description;
            if (Object.keys(payload).length) { await this.api.updateDepartment(realId, payload); await this.refresh(); }
        });
        return dep || null;
    }

    deleteDepartment(id) {
        const realId = this._resolveId(id);
        this._cache.departments = this._cache.departments.filter(x => x.id !== realId && x.id !== id);
        this._persist(async () => { await this.api.deleteDepartment(realId); await this.refresh(); });
        return true;
    }

    addStage(d) {
        const tempId = this._tempId();
        this._cache.stages.push({ id: tempId, department: d.departmentId || d.department, name: d.name, description: d.description || '', created_at: '', updated_at: '' });
        this._persist(async () => {
            const created = await this.api.createStage({ department: this._resolveId(d.departmentId || d.department), name: d.name, description: d.description || '' });
            if (created && created.id) {
                this._idMap[tempId] = created.id;
                const idx = this._cache.stages.findIndex(x => x.id === tempId);
                if (idx !== -1) this._cache.stages[idx] = created;
                await this.refresh();
            }
        });
        return this._mapStage(this._cache.stages.find(x => x.id === tempId));
    }

    updateStage(id, d) {
        const realId = this._resolveId(id);
        const st = this._cache.stages.find(x => x.id === realId || x.id === id);
        if (st) {
            if (d.name !== undefined) st.name = d.name;
            if (d.description !== undefined) st.description = d.description;
            if (d.departmentId !== undefined || d.department !== undefined) st.department = this._resolveId(d.departmentId !== undefined ? d.departmentId : d.department);
        }
        this._persist(async () => {
            const payload = {};
            if (d.name !== undefined) payload.name = d.name;
            if (d.description !== undefined) payload.description = d.description;
            if (d.departmentId !== undefined || d.department !== undefined) payload.department = this._resolveId(d.departmentId !== undefined ? d.departmentId : d.department);
            if (Object.keys(payload).length) { await this.api.updateStage(realId, payload); await this.refresh(); }
        });
        return st ? this._mapStage(st) : null;
    }

    deleteStage(id) {
        const realId = this._resolveId(id);
        this._cache.stages = this._cache.stages.filter(x => x.id !== realId && x.id !== id);
        this._persist(async () => { await this.api.deleteStage(realId); await this.refresh(); });
        return true;
    }

    addBranch(d) {
        const tempId = this._tempId();
        this._cache.branches.push({ id: tempId, stage: this._resolveId(d.stageId || d.stage), name: d.name, description: d.description || '', created_at: '', updated_at: '' });
        this._persist(async () => {
            const created = await this.api.createBranch({ stage: this._resolveId(d.stageId || d.stage), name: d.name, description: d.description || '' });
            if (created && created.id) {
                this._idMap[tempId] = created.id;
                const idx = this._cache.branches.findIndex(x => x.id === tempId);
                if (idx !== -1) this._cache.branches[idx] = created;
                await this.refresh();
            }
        });
        return this._mapBranch(this._cache.branches.find(x => x.id === tempId));
    }

    updateBranch(id, d) {
        const realId = this._resolveId(id);
        const br = this._cache.branches.find(x => x.id === realId || x.id === id);
        if (br) {
            if (d.name !== undefined) br.name = d.name;
            if (d.description !== undefined) br.description = d.description;
            if (d.stageId !== undefined || d.stage !== undefined) br.stage = this._resolveId(d.stageId !== undefined ? d.stageId : d.stage);
        }
        this._persist(async () => {
            const payload = {};
            if (d.name !== undefined) payload.name = d.name;
            if (d.description !== undefined) payload.description = d.description;
            if (d.stageId !== undefined || d.stage !== undefined) payload.stage = this._resolveId(d.stageId !== undefined ? d.stageId : d.stage);
            if (Object.keys(payload).length) { await this.api.updateBranch(realId, payload); await this.refresh(); }
        });
        return br ? this._mapBranch(br) : null;
    }

    deleteBranch(id) {
        const realId = this._resolveId(id);
        this._cache.branches = this._cache.branches.filter(x => x.id !== realId && x.id !== id);
        this._persist(async () => { await this.api.deleteBranch(realId); await this.refresh(); });
        return true;
    }

    // Schedule
    _scheduleToApi(d) {
        const payload = {
            day: DAY_TO_API[d.day] || d.day || d.apiDay,
            time: d.time,
            subject: d.subject,
            teacher: this._resolveId(d.teacherId),
            department: d.departmentId ? this._resolveId(d.departmentId) : null,
            stage: d.stageId ? this._resolveId(d.stageId) : null,
            branch: null
        };
        return payload;
    }

    _applyScheduleBranch(d, apiPayload) {
        // free-text branch -> find/create Branch under the stage, keep text as fallback
        const text = this._branchText(d);
        const stageId = this._resolveId(d.stageId);
        if (!text) return Promise.resolve(null);
        return (async () => {
            try {
                const branches = await this.api.getBranches();
                let branch = (branches || []).find(b => b.name === text && (!stageId || b.stage === stageId));
                if (!branch && stageId) {
                    branch = await this.api.createBranch({ name: text, stage: stageId, description: '' });
                }
                return branch && branch.id ? branch.id : null;
            } catch (e) { return null; }
        })().then(branchId => {
            if (branchId) apiPayload.branch = branchId;
            return branchId;
        });
    }

    addScheduleItem(d) {
        const tempId = this._tempId();
        this._cache.schedule.push({
            id: tempId, day: API_TO_DAY[DAY_TO_API[d.day]] || d.day, apiDay: DAY_TO_API[d.day] || d.day,
            time: d.time, subject: d.subject, teacher: this._resolveId(d.teacherId),
            department: d.departmentId ? this._resolveId(d.departmentId) : null,
            stage: d.stageId ? this._resolveId(d.stageId) : null, branch: null,
            teacher_name: ''
        });
        this._extraFor('schedule', tempId).branchText = this._branchText(d);
        this._saveExtra();
        this._persist(async () => {
            const payload = this._scheduleToApi(d);
            await this._applyScheduleBranch(d, payload);
            const created = await this.api.createScheduleItem(payload);
            if (created && created.id) {
                this._idMap[tempId] = created.id;
                const idx = this._cache.schedule.findIndex(x => x.id === tempId);
                const ex = this._extra.schedule ? this._extra.schedule[tempId] : null;
                if (idx !== -1) this._cache.schedule[idx] = created;
                if (ex && this._extra.schedule) {
                    this._extra.schedule[created.id] = ex;
                    delete this._extra.schedule[tempId];
                    this._saveExtra();
                }
                await this.refresh();
            }
        });
        return this._mapSchedule(this._cache.schedule.find(x => x.id === tempId));
    }

    updateScheduleItem(id, d) {
        const realId = this._resolveId(id);
        const item = this._cache.schedule.find(x => x.id === realId || x.id === id);
        if (item) {
            if (d.day !== undefined) { item.apiDay = DAY_TO_API[d.day] || d.day; item.day = API_TO_DAY[item.apiDay] || d.day; }
            if (d.time !== undefined) item.time = d.time;
            if (d.subject !== undefined) item.subject = d.subject;
            if (d.teacherId !== undefined) item.teacher = this._resolveId(d.teacherId);
            if (d.departmentId !== undefined) item.department = this._resolveId(d.departmentId);
            if (d.stageId !== undefined) item.stage = this._resolveId(d.stageId);
        }
        const bt = this._branchText(d);
        if (bt) { this._extraFor('schedule', realId).branchText = bt; this._saveExtra(); }
        this._persist(async () => {
            const payload = {};
            if (d.day !== undefined) payload.day = DAY_TO_API[d.day] || d.day;
            if (d.time !== undefined) payload.time = d.time;
            if (d.subject !== undefined) payload.subject = d.subject;
            if (d.teacherId !== undefined) payload.teacher = this._resolveId(d.teacherId);
            if (d.departmentId !== undefined) payload.department = this._resolveId(d.departmentId);
            if (d.stageId !== undefined) payload.stage = this._resolveId(d.stageId);
            await this._applyScheduleBranch(d, payload);
            if (Object.keys(payload).length) { await this.api.updateScheduleItem(realId, payload); await this.refresh(); }
        });
        return item ? this._mapSchedule(item) : null;
    }

    deleteScheduleItem(id) {
        const realId = this._resolveId(id);
        this._cache.schedule = this._cache.schedule.filter(x => x.id !== realId && x.id !== id);
        this._persist(async () => { await this.api.deleteScheduleItem(realId); await this.refresh(); });
        return true;
    }

    // Attendance
    _attendanceToApi(d) {
        const personId = this._resolveId(d.studentId || d.teacherId || d.staffId || d.personId);
        // Backend Attendance.status only allows present/absent/late — the UI's
        // 'pending' state means the student was not recognized, i.e. absent.
        const status = d.status === 'pending' ? 'absent' : (d.status || 'present');
        const payload = { person: personId, status };
        if (d.date) payload.date = d.date;
        // `time` is a required TimeField on the backend — callers that don't
        // pass one (e.g. teacher end-of-lecture save) must still send it.
        payload.time = d.time
            ? (d.time.length === 5 ? d.time + ':00' : d.time)
            : new Date().toTimeString().substring(0, 8);
        if (d.scheduleId) payload.schedule = this._resolveId(d.scheduleId);
        if (d.location) payload.location = d.location;
        if (d.notes) payload.notes = d.notes;
        if (d.source) payload.source = d.source;
        return payload;
    }

    addAttendance(d) { return this._addAttendanceRecord(d); }
    addStaffAttendance(d) { return this._addAttendanceRecord(d); }

    _addAttendanceRecord(d) {
        const tempId = this._tempId();
        const personId = this._resolveId(d.studentId || d.teacherId || d.staffId || d.personId);
        const person = this._cache.users.find(u => u.id === personId) || {};
        const type = d.staffType || d.type || person.user_type || (d.studentId ? 'student' : d.teacherId ? 'teacher' : null);
        const record = {
            id: tempId, person: personId, personId,
            person_name: person.name || '', person_type: type,
            studentId: type === 'student' ? personId : null,
            teacherId: type === 'teacher' ? personId : null,
            staffId: STAFF_TYPES.includes(type) ? personId : null,
            staffType: STAFF_TYPES.includes(type) ? type : null,
            type, scheduleId: d.scheduleId || null,
            date: d.date || new Date().toISOString().split('T')[0],
            time: (d.time || new Date().toTimeString().substring(0, 5)),
            status: d.status || 'present', source: d.source || 'manual',
            location: d.location || '', notes: d.notes || ''
        };
        this._cache.attendance.push(record);
        this._persist(async () => {
            try {
                const created = await this.api.createAttendance(this._attendanceToApi(d));
                if (created && created.id) {
                    const idx = this._cache.attendance.findIndex(x => x.id === tempId);
                    if (idx !== -1) this._cache.attendance[idx] = created;
                    await this.refresh();
                }
            } catch (e) {
                // Attendance may be rejected by backend permissions; drop optimistic record
                this._cache.attendance = this._cache.attendance.filter(x => x.id !== tempId);
                await this.refresh();
                throw e;
            }
        });
        return this._mapAttendance(record);
    }

    // Face profiles
    createFaceProfile(d) {
        this._persist(async () => { await this.api.createFaceProfile(d); await this.refresh(); });
        return d;
    }
    updateFaceProfile(id, d) {
        this._persist(async () => { await this.api.updateFaceProfile(id, d); await this.refresh(); });
        return d;
    }
    deleteFaceProfile(id) {
        this._persist(async () => { await this.api.deleteFaceProfile(id); await this.refresh(); });
        return true;
    }

    // Auth helpers (async, delegate to api client)
    async login(username, password) { return this.api ? this.api.login(username, password) : { success: false }; }
    async logout() { return this.api ? this.api.logout() : null; }
    async getCurrentUser() { return this.api ? this.api.getCurrentUser() : null; }
}

const db = new Database();
