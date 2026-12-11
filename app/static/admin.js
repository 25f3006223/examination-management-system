/* Vue interaction layer for the administrator dashboard. */
const csrfForAdmin = async () => {
  const response = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || 'Could not initialize a secure session.');
  return payload.csrf_token;
};

const adminRoot = document.querySelector('#admin-app');
if (adminRoot) {
  Vue.createApp({
    delimiters: ['[[', ']]'],
    data() {
      return {
        activeTab: 'overview',
        tabs: [
          { id: 'overview', label: 'Overview' },
          { id: 'courses', label: 'Courses' },
          { id: 'exams', label: 'Examinations & rubrics' },
          { id: 'examiners', label: 'Examiners' },
          { id: 'students', label: 'Students' },
          { id: 'slots', label: 'Examination slots' },
          { id: 'bookings', label: 'Bookings & history' },
        ],
        countCards: [
          { key: 'courses', label: 'Courses' },
          { key: 'examinations', label: 'Examinations' },
          { key: 'examiners', label: 'Examiners' },
          { key: 'students', label: 'Students' },
          { key: 'slots', label: 'Examination slots' },
          { key: 'bookings', label: 'Bookings' },
        ],
        searchGroups: [
          { key: 'students', label: 'Students' },
          { key: 'examiners', label: 'Examiners' },
          { key: 'examinations', label: 'Examinations' },
          { key: 'bookings', label: 'Bookings' },
        ],
        counts: {},
        courses: [],
        examinations: [],
        examiners: [],
        students: [],
        slots: [],
        bookings: [],
        phaseSelection: {},
        slotExaminer: {},
        bookingSlot: {},
        courseForm: { id: null, code: '', name: '', description: '', status: 'active' },
        examForm: {
          id: null, course_id: '', name: '', exam_type: 'Viva', duration_minutes: 30,
          maximum_marks: 100, slot_creation_start: '', slot_creation_end: '',
          booking_start: '', booking_end: '', status: 'draft', instructions: '',
        },
        examinerForm: { full_name: '', email: '', password: '', phone: '', department: '', contact_details: '' },
        rubricForm: { id: null, criterion_name: '', maximum_marks: '', weightage: '', description: '' },
        selectedExam: null,
        rubrics: [],
        assignedExaminers: [],
        assignmentExaminerId: '',
        searchQuery: '',
        searchResults: null,
        jobNotifications: [],
        error: '',
        notice: '',
        busy: false,
      };
    },
    computed: {
      activeCourses() {
        return this.courses.filter((course) => course.status === 'active');
      },
      approvedExaminers() {
        return this.examiners.filter((examiner) => examiner.status === 'approved' && examiner.is_active);
      },
      searchTotal() {
        if (!this.searchResults) return 0;
        return this.searchGroups.reduce((total, group) => total + (this.searchResults[group.key]?.length || 0), 0);
      },
    },
    mounted() {
      this.refreshAll();
      this.refreshJobNotifications();
      window.setInterval(() => this.refreshJobNotifications(), 20000);
    },
    methods: {
      async api(path, method = 'GET', body = undefined) {
        const options = { method, credentials: 'same-origin', headers: {} };
        if (body !== undefined) {
          options.headers['Content-Type'] = 'application/json';
          options.body = JSON.stringify(body);
        }
        if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
          options.headers['X-CSRF-Token'] = await csrfForAdmin();
        }
        const response = await fetch(path, options);
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.error || 'The request could not be completed.');
        return payload;
      },
      async perform(action, successMessage = '') {
        this.error = '';
        this.notice = '';
        this.busy = true;
        try {
          await action();
          if (successMessage) this.notice = successMessage;
          return true;
        } catch (error) {
          this.error = error.message || 'A network error occurred. Please try again.';
          return false;
        } finally {
          this.busy = false;
        }
      },
      async loadAll() {
        const [overview, courses, examinations, examiners, students, slots, bookings] = await Promise.all([
            this.api('/api/admin/overview'),
            this.api('/api/admin/courses'),
            this.api('/api/admin/examinations'),
            this.api('/api/admin/examiners'),
            this.api('/api/admin/students'),
            this.api('/api/admin/slots'),
            this.api('/api/admin/bookings'),
          ]);
          this.counts = overview.counts;
          this.courses = courses.items;
          this.examinations = examinations.items;
          this.phaseSelection = Object.fromEntries(this.examinations.map((exam) => [exam.id, exam.status]));
          this.examiners = examiners.items;
          this.students = students.items;
          this.slots = slots.items;
          this.bookings = bookings.items;
          this.slotExaminer = Object.fromEntries(this.slots.map((slot) => [slot.id, String(slot.examiner_id)]));
          this.bookingSlot = Object.fromEntries(this.bookings.map((booking) => [booking.id, '']));
      },
      async refreshAll() {
        await this.perform(() => this.loadAll());
      },
      async refreshJobNotifications() {
        try {
          const response = await this.api('/api/jobs/notifications');
          this.jobNotifications = response.items;
        } catch (_) {}
      },
      async requestHistoryExport(kind) {
        await this.perform(async () => {
          await this.api('/api/jobs/exports', 'POST', { kind });
          await this.refreshJobNotifications();
        }, 'CSV export queued. This panel will show a download link when it is ready.');
      },
      statusLabel(value) {
        return ({ draft: 'Draft', slot_creation: 'Slot creation', booking_open: 'Booking open', closed: 'Closed', completed: 'Completed' })[value] || value;
      },
      dateLabel(value) {
        if (!value) return 'Not set';
        return new Date(value).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
      },
      slotsForExam(examinationId) {
        return this.slots.filter((slot) => slot.examination_id === examinationId && !['cancelled', 'completed'].includes(slot.status));
      },
      resetCourse() {
        this.courseForm = { id: null, code: '', name: '', description: '', status: 'active' };
      },
      editCourse(course) {
        this.courseForm = { ...course };
      },
      async saveCourse() {
        const form = { ...this.courseForm };
        const isEdit = Boolean(form.id);
        const ok = await this.perform(async () => {
          await this.api(isEdit ? `/api/admin/courses/${form.id}` : '/api/admin/courses', isEdit ? 'PATCH' : 'POST', form);
          this.resetCourse();
          await this.loadAll();
        }, isEdit ? 'Course updated.' : 'Course added.');
        return ok;
      },
      async removeCourse(course) {
        if (!window.confirm(`Remove course ${course.code}? Courses with examinations can be deactivated instead.`)) return;
        await this.perform(async () => {
          await this.api(`/api/admin/courses/${course.id}`, 'DELETE');
          await this.loadAll();
        }, 'Course removed.');
      },
      resetExam() {
        this.examForm = {
          id: null, course_id: '', name: '', exam_type: 'Viva', duration_minutes: 30,
          maximum_marks: 100, slot_creation_start: '', slot_creation_end: '',
          booking_start: '', booking_end: '', status: 'draft', instructions: '',
        };
      },
      editExam(exam) {
        this.examForm = {
          id: exam.id, course_id: String(exam.course_id), name: exam.name,
          exam_type: exam.exam_type, duration_minutes: exam.duration_minutes,
          maximum_marks: exam.maximum_marks, slot_creation_start: exam.slot_creation_start || '',
          slot_creation_end: exam.slot_creation_end || '', booking_start: exam.booking_start || '',
          booking_end: exam.booking_end || '', status: exam.status, instructions: exam.instructions,
        };
        window.scrollTo({ top: 0, behavior: 'smooth' });
      },
      async saveExam() {
        const form = { ...this.examForm };
        const isEdit = Boolean(form.id);
        await this.perform(async () => {
          await this.api(isEdit ? `/api/admin/examinations/${form.id}` : '/api/admin/examinations', isEdit ? 'PATCH' : 'POST', form);
          this.resetExam();
          await this.loadAll();
        }, isEdit ? 'Examination updated.' : 'Examination created.');
      },
      async removeExam(exam) {
        if (!window.confirm(`Remove “${exam.name}”? Examinations with bookings must remain for history.`)) return;
        await this.perform(async () => {
          await this.api(`/api/admin/examinations/${exam.id}`, 'DELETE');
          await this.loadAll();
        }, 'Examination removed.');
      },
      async setLifecycle(exam, status) {
        await this.perform(async () => {
          await this.api(`/api/admin/examinations/${exam.id}/lifecycle`, 'PATCH', { status });
          await this.loadAll();
        }, `Examination phase set to ${this.statusLabel(status)}.`);
      },
      async manageRubrics(exam) {
        await this.perform(async () => {
          this.selectedExam = exam;
          const [rubricResponse, assignmentResponse] = await Promise.all([
            this.api(`/api/admin/examinations/${exam.id}/rubrics`),
            this.api(`/api/admin/examinations/${exam.id}/assignments`),
          ]);
          this.rubrics = rubricResponse.items;
          this.assignedExaminers = assignmentResponse.items;
          this.assignmentExaminerId = '';
          this.resetRubric();
        });
      },
      async assignExaminer() {
        if (!this.selectedExam || !this.assignmentExaminerId) return;
        await this.perform(async () => {
          await this.api(`/api/admin/examinations/${this.selectedExam.id}/assignments`, 'POST', {
            examiner_id: this.assignmentExaminerId,
          });
          const result = await this.api(`/api/admin/examinations/${this.selectedExam.id}/assignments`);
          this.assignedExaminers = result.items;
          this.assignmentExaminerId = '';
          await this.loadAll();
        }, 'Examiner assigned to examination.');
      },
      async removeAssignment(examiner) {
        if (!this.selectedExam || !window.confirm(`Remove ${examiner.full_name} from this examination?`)) return;
        await this.perform(async () => {
          await this.api(`/api/admin/examinations/${this.selectedExam.id}/assignments/${examiner.id}`, 'DELETE');
          this.assignedExaminers = this.assignedExaminers.filter((item) => item.id !== examiner.id);
          await this.loadAll();
        }, 'Examiner assignment removed.');
      },
      resetRubric() {
        this.rubricForm = { id: null, criterion_name: '', maximum_marks: '', weightage: '', description: '' };
      },
      editRubric(item) {
        this.rubricForm = { ...item };
      },
      async saveRubric() {
        if (!this.selectedExam) return;
        const form = { ...this.rubricForm };
        if (form.weightage === '' || form.weightage === null) form.weightage = 0;
        const isEdit = Boolean(form.id);
        await this.perform(async () => {
          await this.api(isEdit ? `/api/admin/rubrics/${form.id}` : `/api/admin/examinations/${this.selectedExam.id}/rubrics`, isEdit ? 'PATCH' : 'POST', form);
          const result = await this.api(`/api/admin/examinations/${this.selectedExam.id}/rubrics`);
          this.rubrics = result.items;
          this.resetRubric();
          await this.loadAll();
        }, isEdit ? 'Rubric criterion updated.' : 'Rubric criterion added.');
      },
      async removeRubric(item) {
        if (!window.confirm(`Remove criterion “${item.criterion_name}”?`)) return;
        await this.perform(async () => {
          await this.api(`/api/admin/rubrics/${item.id}`, 'DELETE');
          const result = await this.api(`/api/admin/examinations/${this.selectedExam.id}/rubrics`);
          this.rubrics = result.items;
          await this.loadAll();
        }, 'Rubric criterion removed.');
      },
      async createExaminer() {
        const form = { ...this.examinerForm };
        await this.perform(async () => {
          await this.api('/api/admin/examiners', 'POST', form);
          this.examinerForm = { full_name: '', email: '', password: '', phone: '', department: '', contact_details: '' };
          await this.loadAll();
        }, 'Examiner account created in pending status.');
      },
      async setExaminerStatus(examiner, status) {
        await this.perform(async () => {
          await this.api(`/api/admin/examiners/${examiner.id}/status`, 'PATCH', { status });
          await this.loadAll();
        }, `Examiner ${status === 'approved' ? 'approved' : 'deactivated'}.`);
      },
      async setStudentStatus(student, isActive) {
        await this.perform(async () => {
          await this.api(`/api/admin/students/${student.id}/status`, 'PATCH', { is_active: isActive });
          await this.loadAll();
        }, `Student ${isActive ? 'reactivated' : 'deactivated'}.`);
      },
      async reassignSlot(slot) {
        const examinerId = this.slotExaminer[slot.id];
        await this.perform(async () => {
          await this.api(`/api/admin/slots/${slot.id}/examiner`, 'PATCH', { examiner_id: examinerId });
          await this.loadAll();
        }, 'Slot examiner updated.');
      },
      async reschedule(booking) {
        const slotId = this.bookingSlot[booking.id];
        await this.perform(async () => {
          await this.api(`/api/admin/bookings/${booking.id}/reschedule`, 'PATCH', { slot_id: slotId });
          await this.loadAll();
        }, 'Booking rescheduled.');
      },
      async setResultPublication(booking, published) {
        const action = published ? 'publish' : 'unpublish';
        if (!window.confirm(`${action[0].toUpperCase()}${action.slice(1)} the result for ${booking.student_name}?`)) return;
        await this.perform(async () => {
          await this.api(`/api/admin/bookings/${booking.id}/publication`, 'PATCH', { published });
          await this.loadAll();
        }, `Result ${published ? 'published' : 'unpublished'}.`);
      },
      async searchRecords() {
        if (!this.searchQuery) return;
        await this.perform(async () => {
          this.searchResults = await this.api(`/api/admin/search?q=${encodeURIComponent(this.searchQuery)}`);
        });
      },
      async logout() {
        await this.perform(async () => {
          const csrf = await csrfForAdmin();
          const response = await fetch('/api/auth/logout', {
            method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf },
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || 'Sign out failed.');
          window.location.assign(result.redirect_url);
        });
      },
    },
  }).mount(adminRoot);
}
