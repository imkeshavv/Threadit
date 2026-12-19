// MindMesh — main.js

// Apply saved theme immediately
(function initTheme() {
    const saved = localStorage.getItem('mm_theme') || 'dark';
    if (saved === 'dark') {
        document.documentElement.setAttribute('data-theme', 'dark');
    } else {
        document.documentElement.removeAttribute('data-theme');
    }
})();

function toggleTheme() {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    const next = isDark ? 'light' : 'dark';
    if (next === 'dark') {
        document.documentElement.setAttribute('data-theme', 'dark');
    } else {
        document.documentElement.removeAttribute('data-theme');
    }
    localStorage.setItem('mm_theme', next);
    const btn = document.getElementById('theme-toggle-btn');
    if (btn) btn.textContent = next === 'dark' ? '☀️ Light' : '🌙 Dark';
}

document.addEventListener('DOMContentLoaded', () => {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    const btn = document.getElementById('theme-toggle-btn');
    if (btn) btn.textContent = isDark ? '☀️ Light' : '🌙 Dark';
});

function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
}

function showLoginMsg() {
    const el = document.getElementById("guest-msg");
    if (el) el.style.display = "block";
}

async function votePost(postId, kind, btn) {
    try {
        const res = await fetch(`/${kind}/${postId}`, {
            method: 'POST',
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'X-CSRF-Token': getCsrfToken()
            }
        });
        if (!res.ok) return;
        const data = await res.json();
        const scoreEl = document.getElementById(`score-${postId}`);
        if (scoreEl) scoreEl.textContent = data.score;

        const col = btn.closest('.vote-col');
        if (col) {
            const buttons = col.querySelectorAll('.vote-btn');
            buttons[0].classList.toggle('active-like', data.user_liked);
            buttons[1].classList.toggle('active-dislike', data.user_disliked);
        }
    } catch (err) {
        console.error('Vote failed:', err);
    }
}

async function voteDetail(postId, kind) {
    try {
        const res = await fetch(`/${kind}/${postId}`, {
            method: 'POST',
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'X-CSRF-Token': getCsrfToken()
            }
        });
        if (!res.ok) return;
        const data = await res.json();
        const likesEl = document.getElementById('detail-likes');
        const dislikesEl = document.getElementById('detail-dislikes');
        if (likesEl) likesEl.textContent = data.likes;
        if (dislikesEl) dislikesEl.textContent = data.dislikes;

        const box = document.getElementById('detail-reactions');
        if (box) {
            const btns = box.querySelectorAll('.reaction-btn');
            btns[0].classList.toggle('active-like', data.user_liked);
            btns[1].classList.toggle('active-dislike', data.user_disliked);
        }
    } catch (err) {
        console.error('Vote failed:', err);
    }
}

async function toggleBookmark(postId, btn) {
    try {
        const res = await fetch(`/bookmark/${postId}`, {
            method: 'POST',
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'X-CSRF-Token': getCsrfToken()
            }
        });
        if (!res.ok) return;
        const data = await res.json();
        btn.classList.toggle('bookmarked', data.bookmarked);
        btn.textContent = data.bookmarked ? '🔖 Saved' : '🔖 Save';
    } catch (err) {
        console.error('Bookmark failed:', err);
    }
}

async function votePoll(optionId) {
    try {
        const res = await fetch(`/poll/vote/${optionId}`, {
            method: 'POST',
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'X-CSRF-Token': getCsrfToken()
            }
        });
        if (!res.ok) return;
        const data = await res.json();
        const box = document.getElementById('poll-box');
        if (!box) return;
        const btns = box.querySelectorAll('.poll-option');
        data.options.forEach((opt, idx) => {
            if (!btns[idx]) return;
            const pct = data.total > 0 ? Math.round((opt.votes * 100) / data.total) : 0;
            btns[idx].classList.toggle('selected', opt.id === data.selected);
            const bar = btns[idx].querySelector('.poll-bar');
            const pctEl = btns[idx].querySelector('.poll-pct');
            if (bar) bar.style.width = `${pct}%`;
            if (pctEl) pctEl.textContent = `${pct}% (${opt.votes})`;
        });
        const totalEl = box.querySelector('.poll-total');
        if (totalEl) totalEl.textContent = `${data.total} total vote(s)`;
    } catch (err) {
        console.error('Poll vote failed:', err);
    }
}

function toggleReplyForm(commentId) {
    const form = document.getElementById(`reply-form-${commentId}`);
    if (!form) return;
    form.style.display = form.style.display === 'none' ? 'flex' : 'none';
}

function addPollOption() {
    const list = document.getElementById('poll-options-list');
    if (!list || list.children.length >= 6) return;
    const div = document.createElement('div');
    div.className = 'form-group';
    const input = document.createElement('input');
    input.type = 'text';
    input.name = 'poll_options[]';
    input.placeholder = `Option ${list.children.length + 1}`;
    div.appendChild(input);
    list.appendChild(div);
}


async function toggleFollowTopic(categoryId, btn) {
    try {
        const res = await fetch(`/topic/follow/${categoryId}`, {
            method: 'POST',
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'X-CSRF-Token': getCsrfToken()
            }
        });
        if (!res.ok) return;
        const data = await res.json();
        btn.classList.toggle('following', data.following);
        btn.textContent = data.following ? 'Following' : '+ Follow';
    } catch (err) {
        console.error('Follow failed:', err);
    }
}

async function voteComment(commentId, voteVal, btn) {
    try {
        const body = new URLSearchParams({ vote: voteVal });
        const res = await fetch(`/comment/${commentId}/vote`, {
            method: 'POST',
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'X-CSRF-Token': getCsrfToken(),
                'Content-Type': 'application/x-www-form-urlencoded'
            },
            body
        });
        if (!res.ok) return;
        const data = await res.json();
        const scoreEl = document.getElementById(`cscore-${commentId}`);
        if (scoreEl) scoreEl.textContent = data.score;

        const grp = btn.closest('.comment-vote-group');
        if (grp) {
            const btns = grp.querySelectorAll('button');
            btns[0].classList.toggle('voted-up', data.user_vote === 1);
            btns[1].classList.toggle('voted-down', data.user_vote === -1);
        }
    } catch (err) {
        console.error('Comment vote failed:', err);
    }
}

function copyPostLink(url, btn) {
    if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(() => {
            const orig = btn.textContent;
            btn.textContent = '✓ Copied!';
            setTimeout(() => { btn.textContent = orig; }, 1600);
        });
    }
}
