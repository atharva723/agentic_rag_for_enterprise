# login/

The login page, at `/login/`. **Sign In** and **Create Account** are on one card. When email confirmation is on, creating an account says "check your email" and offers to send the email again. The link in that email opens this page, which signs the person in and opens the chat. A login the server refuses (401) sends the person here with "Your sign-in ended".

- `index.html` - the page. It loads `/shared/vendor/supabase.js`, `common.js` and `auth.js`, then `login.js`.
- `login.js` - the two tabs and the form, and what each answer says in plain words. The sign-in itself is `shared/auth.js`.
- `login.css` - the few styles that only this page uses (the card and its tabs). The rest come from `shared/base.css`.
