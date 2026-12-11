/* Vue interaction layer for the student dashboard. */
const csrfForStudent = async () => {
  const response = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || 'Could not initialize a secure session.');
  return payload.csrf_token;
};

const studentRoot = document.querySelector('#student-app');
if (studentRoot) {
  Vue.createApp({
    delimiters: ['[[', ']]'],
    data() {
      return {
        fullName: studentRoot.dataset.name,
        activeTab: 'home',
        tabs: [
          { id: 'home', label: 'Overview' },
          { id: 'examinations', label: 'Find examinations' },
          { id: 'schedule', label: 'My schedule' },
          { id: 'history', label: 'History & results' },
          { id: 'profile', label: 'Profile' },
        ],
        countCards: [
          { key: 'examinations', label: 'Open examinations' },
          { key: 'upcoming', label: 'Upcoming bookings' },
          { key: 'bookings', label: 'Booking records' },
          { key: 'results', label: 'Published results' },
        ],
        profile: { full_name: '', email: '', phone: '' },
        examinations: [],
        bookings: [],
        selectedExam: null,
        availableSlots: [],
        searchQuery: '',
        courseFilter: '',
        typeFilter: '',
        error: '',
        notice: '',
        jobNotifications: [],
        busy: false,
      };
    },
    computed: {
      courses() {
        const seen = new Map();
        for (const exam of this.examinations) {
          if (!seen.has(exam.course_id)) {
            seen.set(exam.course_id, { id: exam.course_id, code: exam.course_code, name: exam.course_name });
          }
        }
        return [...seen.values()].sort((a, b) => a.code.localeCompare(b.code));
      },
      filteredExaminations() {
        const query = this.searchQuery.toLowerCase();
        return this.examinations.filter((exam) => {
          const matchesText = !query || [exam.name, exam.exam_type, exam.course_code, exam.course_name]
            .some((value) => String(value).toLowerCase().includes(query));
          const matchesCourse = !this.courseFilter || String(exam.course_id) === this.courseFilter;
          const matchesType = !this.typeFilter || exam.exam_type === this.typeFilter;
          return matchesText && matchesCourse && matchesType;
        });
      },
      upcomingBookings() {
        const now = Date.now();
        return this.bookings.filter((booking) => booking.status === 'booked' && new Date(booking.starts_at).getTime() >= now)
          .sort((a, b) => new Date(a.starts_at) - new Date(b.starts_at));
      },
      publishedBookings() {
        return this.bookings.filter((booking) => booking.result_published && booking.evaluation);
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
          options.headers['X-CSRF-Token'] = await csrfForStudent();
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
        const [profile, examinations, bookings] = await Promise.all([
          this.api('/api/student/profile'),
          this.api('/api/student/examinations'),
          this.api('/api/student/bookings'),
        ]);
        this.profile = profile.profile;
        this.examinations = examinations.items;
        this.bookings = bookings.items;
        if (this.selectedExam) {
          const refreshed = this.examinations.find((exam) => exam.id === this.selectedExam.id);
          if (refreshed) this.selectedExam = refreshed;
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
      async requestHistoryExport(kind) {
        await this.perform(async () => {
          await this.api('/api/jobs/exports', 'POST', { kind });
          await this.refreshJobNotifications();
        }, 'CSV export queued. This panel will show a download link when it is ready.');
      },
      countValue(key) {
        if (key === 'examinations') return this.examinations.length;
        if (key === 'upcoming') return this.upcomingBookings.length;
        if (key === 'bookings') return this.bookings.length;
        if (key === 'results') return this.publishedBookings.length;
        return 0;
      },
      dateLabel(value) {
        if (!value) return 'Not set';
        return new Date(value).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
      },
      eventLabel(action) {
        return ({ booked: 'Booked a slot', rebooked: 'Booked another slot after cancellation', cancelled: 'Cancelled booking', rescheduled: 'Booking rescheduled', examiner_reassigned: 'Slot examiner changed', evaluated: 'Evaluation submitted', result_published: 'Result published', result_unpublished: 'Result unpublished' })[action] || action;
      },
      canCancel(booking) {
        return booking.status === 'booked' && booking.booking_deadline
          && Date.now() < new Date(booking.booking_deadline).getTime();
      },
      async loadExaminations() {
        await this.perform(async () => {
          const response = await this.api('/api/student/examinations');
          this.examinations = response.items;
        });
      },
      async showSlots(exam) {
        await this.perform(async () => {
          const response = await this.api(`/api/student/examinations/${exam.id}/slots`);
          this.selectedExam = exam;
          this.availableSlots = response.items;
          if (!response.booking_window_open) this.notice = 'Booking is not inside the configured booking window yet.';
          await this.$nextTick();
          this.$refs.availableTimesPanel?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
      },
      async bookSlot(slot) {
        if (!this.selectedExam) return;
        await this.perform(async () => {
          await this.api('/api/student/bookings', 'POST', { slot_id: slot.id });
          await this.loadAll();
          if (this.selectedExam) {
            const response = await this.api(`/api/student/examinations/${this.selectedExam.id}/slots`);
            this.availableSlots = response.items;
          }
        }, 'Examination slot booked.');
      },
      async cancelBooking(booking) {
        if (!window.confirm(`Cancel your booking for ${booking.examination_name}?`)) return;
        await this.perform(async () => {
          await this.api(`/api/student/bookings/${booking.id}/cancel`, 'POST', {});
          await this.loadAll();
        }, 'Booking cancelled.');
      },
      async saveProfile() {
        const body = { full_name: this.profile.full_name, phone: this.profile.phone };
        await this.perform(async () => {
          const response = await this.api('/api/student/profile', 'PATCH', body);
          this.profile = response.profile;
        }, 'Profile updated.');
      },
      async logout() {
        await this.perform(async () => {
          const csrf = await csrfForStudent();
          const response = await fetch('/api/auth/logout', {
            method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf },
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || 'Sign out failed.');
          window.location.assign(result.redirect_url);
        });
      },
    },
  }).mount(studentRoot);
}
