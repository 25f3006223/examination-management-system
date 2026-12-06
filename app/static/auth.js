/* Vue-driven sign-in, student registration, and role dashboard interactions. */
const csrfToken = async () => {
  const response = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
  if (!response.ok) throw new Error('Could not initialize a secure session. Refresh and try again.');
  return (await response.json()).csrf_token;
};

const authRoot = document.querySelector('#auth-app');
if (authRoot) {
  const params = new URLSearchParams(window.location.search);
  Vue.createApp({
    delimiters: ['[[', ']]'],
    data() {
      return {
        mode: authRoot.dataset.mode,
        form: { full_name: '', email: '', password: '' },
        error: '',
        notice: params.get('registered') === '1' ? 'Account created. Sign in to continue.' : '',
        busy: false,
      };
    },
    methods: {
      async submit() {
        this.error = '';
        this.busy = true;
        try {
          const token = await csrfToken();
          const endpoint = this.mode === 'register' ? '/api/auth/register' : '/api/auth/login';
          const response = await fetch(endpoint, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': token },
            body: JSON.stringify(this.form),
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || 'The request could not be completed.');
          if (result.redirect_url) window.location.assign(result.redirect_url);
        } catch (error) {
          this.error = error.message || 'A network error occurred. Please try again.';
        } finally {
          this.busy = false;
        }
      },
    },
  }).mount(authRoot);
}

const dashboardRoot = document.querySelector('#dashboard-app');
if (dashboardRoot) {
  const role = dashboardRoot.dataset.role;
  const labels = { admin: 'Administrator', examiner: 'Examiner', student: 'Student' };
  Vue.createApp({
    delimiters: ['[[', ']]'],
    data() {
      return {
        roleLabel: labels[role] || 'Portal',
        fullName: dashboardRoot.dataset.name,
        email: dashboardRoot.dataset.email,
        busy: false,
        error: '',
      };
    },
    methods: {
      async logout() {
        this.busy = true;
        this.error = '';
        try {
          const token = await csrfToken();
          const response = await fetch('/api/auth/logout', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-CSRF-Token': token },
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || 'Sign out failed.');
          window.location.assign(result.redirect_url);
        } catch (error) {
          this.error = error.message || 'A network error occurred. Please try again.';
        } finally {
          this.busy = false;
        }
      },
    },
  }).mount(dashboardRoot);
}
