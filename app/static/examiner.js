/* Vue interaction layer for the examiner dashboard. */
const csrfForExaminer = async () => {
  const response = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || 'Could not initialize a secure session.');
  return payload.csrf_token;
};

const examinerRoot = document.querySelector('#examiner-app');
if (examinerRoot) {
  Vue.createApp({
    delimiters: ['[[', ']]'],
    data() {
      return {
        fullName: examinerRoot.dataset.name,
        activeTab: 'overview',
        tabs: [
          { id: 'overview', label: 'Overview & examinations' },
          { id: 'slots', label: 'My slots' },
          { id: 'students', label: 'Booked students & evaluations' },
        ],
        countCards: [
          { key: 'assigned_examinations', label: 'Assigned examinations' },
          { key: 'created_slots', label: 'Created slots' },
          { key: 'booked_students', label: 'Booked students' },
          { key: 'pending_evaluations', label: 'Pending evaluations' },
        ],
        counts: {},
        examinations: [],
        slots: [],
        bookings: [],
        slotForm: { id: null, examination_id: '', starts_at: '', ends_at: '', capacity: 1, meeting_link: '' },
        selectedBookingId: null,
        evaluationDrafts: {},
        error: '',
        notice: '',
        jobNotifications: [],
        busy: false,
      };
    },
    computed: {
      openExaminations() {
        return this.examinations.filter((exam) => exam.slot_creation_open);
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
          options.headers['X-CSRF-Token'] = await csrfForExaminer();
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
        const [overview, examinations, slots, bookings] = await Promise.all([
          this.api('/api/examiner/overview'),
          this.api('/api/examiner/examinations'),
          this.api('/api/examiner/slots'),
          this.api('/api/examiner/bookings'),
        ]);
        this.counts = overview.counts;
        this.examinations = examinations.items;
        this.slots = slots.items;
        this.bookings = bookings.items;
        if (!this.slotForm.id && !this.slotForm.examination_id && this.openExaminations.length) {
          this.slotForm.examination_id = String(this.openExaminations[0].id);
        }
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
      async requestHistoryExport() {
        await this.perform(async () => {
          await this.api('/api/jobs/exports', 'POST', { kind: 'exam_history' });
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
      dateInput(value) {
        if (!value) return '';
        const date = new Date(value);
        const pad = (number) => String(number).padStart(2, '0');
        return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
      },
      resetSlot() {
        const initialExamId = this.openExaminations.length ? String(this.openExaminations[0].id) : '';
        this.slotForm = { id: null, examination_id: initialExamId, starts_at: '', ends_at: '', capacity: 1, meeting_link: '' };
      },
      editSlot(slot) {
        this.slotForm = {
          id: slot.id,
          examination_id: String(slot.examination_id),
          starts_at: this.dateInput(slot.starts_at),
          ends_at: this.dateInput(slot.ends_at),
          capacity: slot.capacity,
          meeting_link: slot.meeting_link,
        };
        window.scrollTo({ top: 0, behavior: 'smooth' });
      },
      async saveSlot() {
        const form = { ...this.slotForm };
        const editing = Boolean(form.id);
        await this.perform(async () => {
          await this.api(editing ? `/api/examiner/slots/${form.id}` : '/api/examiner/slots', editing ? 'PATCH' : 'POST', form);
          this.resetSlot();
          await this.loadAll();
        }, editing ? 'Examination slot updated.' : 'Examination slot created.');
      },
      async deleteSlot(slot) {
        if (!window.confirm(`Remove your slot for ${slot.examination_name}?`)) return;
        await this.perform(async () => {
          await this.api(`/api/examiner/slots/${slot.id}`, 'DELETE');
          await this.loadAll();
        }, 'Examination slot removed.');
      },
      openEvaluation(booking) {
        this.selectedBookingId = booking.id;
        const priorScores = booking.evaluation?.scores || [];
        const scores = {};
        for (const criterion of booking.rubric_criteria) {
          const prior = priorScores.find((score) => score.rubric_id === criterion.id);
          scores[criterion.id] = {
            marks: prior ? prior.marks : '',
            remarks: prior ? prior.remarks : '',
          };
        }
        this.evaluationDrafts[booking.id] = {
          remarks: booking.evaluation?.remarks || '',
          scores,
        };
      },
      async submitEvaluation(booking) {
        const draft = this.evaluationDrafts[booking.id];
        const scores = Object.entries(draft.scores).map(([rubricId, score]) => ({
          rubric_id: Number(rubricId),
          marks: score.marks,
          remarks: score.remarks,
        }));
        await this.perform(async () => {
          await this.api(`/api/examiner/bookings/${booking.id}/evaluation`, 'POST', {
            scores,
            remarks: draft.remarks,
          });
          await this.loadAll();
        }, 'Evaluation submitted.');
      },
      async logout() {
        await this.perform(async () => {
          const csrf = await csrfForExaminer();
          const response = await fetch('/api/auth/logout', {
            method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf },
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || 'Sign out failed.');
          window.location.assign(result.redirect_url);
        });
      },
    },
  }).mount(examinerRoot);
}
