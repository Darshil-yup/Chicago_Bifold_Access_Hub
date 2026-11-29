import base64
import os

logo_path = r'd:\project\Inventory App_Offline_HUB\inventory\frontend\assets\images\logo.png'
with open(logo_path, 'rb') as f:
    logo_b64 = base64.b64encode(f.read()).decode('utf-8')

template_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Access Hub — Owner Sync Dashboard</title>
    <style>
        :root {{
            /* Brand Colors (Extracted from Chicago Bifold Logo) */
            --brand-red: #BF161B;
            --brand-red-hover: #A31217;
            --brand-red-light: #FEE2E2;
            --brand-blue: #004485;
            --brand-blue-hover: #003366;
            --brand-blue-light: #EFF6FF;

            /* Light Theme Foundation (matching worker app LIGHT_COLORS) */
            --bg-color: #F8FAFC;         /* Slate 50 */
            --card-bg: #FFFFFF;
            --card-secondary: #F1F5F9;   /* Slate 100 */
            --border-color: #E2E8F0;     /* Slate 200 */
            --border-subtle: #F1F5F9;    /* Slate 100 */
            
            /* Text Typography */
            --text-primary: #0F172A;     /* Slate 900 */
            --text-secondary: #64748B;   /* Slate 500 */
            --text-muted: #94A3B8;       /* Slate 400 */
            
            /* Status Semantic Colors (Visually distinct from Brand Red) */
            --success-bg: #ECFDF5;       /* Emerald 50 */
            --success-border: #A7F3D0;   /* Emerald 200 */
            --success-text: #065F46;     /* Emerald 800 */
            --success-icon: #10B981;     /* Emerald 500 */

            --danger-bg: #FEF2F2;        /* Red 50 */
            --danger-border: #FECACA;    /* Red 200 */
            --danger-text: #991B1B;      /* Red 800 */
            --danger-icon: #EF4444;      /* Red 500 */

            --warning-bg: #FFFBEB;       /* Amber 50 */
            --warning-border: #FDE68A;   /* Amber 200 */
            --warning-text: #92400E;     /* Amber 800 */
            
            --badge-pill-bg: #F1F5F9;    /* Slate 100 */
            --badge-pill-border: #CBD5E1;/* Slate 300 */
            --badge-pill-text: #334155;  /* Slate 700 */

            --shadow-sm: 0 1px 3px 0 rgba(0, 0, 0, 0.06), 0 1px 2px 0 rgba(0, 0, 0, 0.04);
            --shadow-md: 0 4px 6px -1px rgba(0, 0, 0, 0.08), 0 2px 4px -2px rgba(0, 0, 0, 0.05);
            --shadow-lg: 0 10px 15px -3px rgba(0, 0, 0, 0.08), 0 4px 6px -4px rgba(0, 0, 0, 0.05);
        }}

        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }}

        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            background-color: var(--bg-color);
            color: var(--text-primary);
            line-height: 1.5;
            padding: 2.25rem 1.5rem;
            min-height: 100vh;
        }}

        .container {{
            max-width: 1200px;
            margin: 0 auto;
        }}

        header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 2rem;
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            padding: 1.25rem 1.75rem;
            box-shadow: var(--shadow-sm);
            gap: 1.5rem;
            flex-wrap: wrap;
        }}

        .header-left {{
            display: flex;
            align-items: center;
            gap: 1.25rem;
            flex-wrap: wrap;
        }}

        .brand-logo {{
            height: 42px;
            width: auto;
            object-fit: contain;
            display: block;
        }}

        .header-divider {{
            width: 1px;
            height: 38px;
            background-color: var(--border-color);
        }}

        .header-title h1 {{
            font-size: 1.35rem;
            font-weight: 700;
            color: var(--brand-blue);
            letter-spacing: -0.02em;
        }}

        .header-title p {{
            color: var(--text-secondary);
            font-size: 0.85rem;
            margin-top: 0.2rem;
        }}

        .btn {{
            display: inline-flex;
            align-items: center;
            gap: 0.5rem;
            padding: 0.7rem 1.4rem;
            font-size: 0.9rem;
            font-weight: 600;
            border-radius: 0.5rem;
            border: none;
            cursor: pointer;
            text-decoration: none;
            transition: all 0.15s ease-in-out;
        }}

        /* Primary Button with Extracted Brand Red */
        .btn-primary {{
            background-color: var(--brand-red);
            color: #ffffff;
            box-shadow: 0 4px 12px rgba(191, 22, 27, 0.25);
        }}

        .btn-primary:hover:not(:disabled) {{
            background-color: var(--brand-red-hover);
            box-shadow: 0 6px 16px rgba(191, 22, 27, 0.35);
            transform: translateY(-1px);
        }}

        .btn-primary:active:not(:disabled) {{
            transform: translateY(0);
        }}

        .btn-primary:disabled {{
            background-color: var(--card-secondary);
            color: var(--text-muted);
            border: 1px solid var(--border-color);
            cursor: not-allowed;
            box-shadow: none;
        }}

        /* Summary Stats Cards (Matching Worker App Card Style) */
        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
            gap: 1.25rem;
            margin-bottom: 1.5rem;
        }}

        .stat-card {{
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            padding: 1.35rem 1.5rem;
            display: flex;
            flex-direction: column;
            box-shadow: var(--shadow-sm);
            transition: transform 0.15s ease, box-shadow 0.15s ease;
            border-top: 4px solid var(--border-color);
        }}

        .stat-card:hover {{
            box-shadow: var(--shadow-md);
        }}

        .stat-total {{
            border-top-color: var(--brand-blue);
        }}

        .stat-ready {{
            border-top-color: var(--success-icon);
        }}

        .stat-attention {{
            border-top-color: var(--danger-icon);
        }}

        .stat-label {{
            font-size: 0.8rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--text-secondary);
        }}

        .stat-value {{
            font-size: 2.25rem;
            font-weight: 700;
            margin-top: 0.4rem;
            color: var(--text-primary);
        }}

        .stat-total .stat-value {{
            color: var(--brand-blue);
        }}

        .stat-ready .stat-value {{
            color: var(--success-text);
        }}

        .stat-attention .stat-value {{
            color: var(--danger-text);
        }}

        /* Connected Users Presence Card */
        .connected-users-card {{
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            padding: 1.15rem 1.5rem;
            margin-bottom: 2rem;
            box-shadow: var(--shadow-sm);
        }}

        .connected-users-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 0.85rem;
            padding-bottom: 0.65rem;
            border-bottom: 1px solid var(--border-color);
        }}

        .connected-users-title {{
            display: flex;
            align-items: center;
            gap: 0.5rem;
            font-size: 0.925rem;
            font-weight: 700;
            color: var(--brand-blue);
        }}

        .online-badge {{
            font-size: 0.75rem;
            font-weight: 600;
            padding: 0.2rem 0.6rem;
            border-radius: 9999px;
            background-color: var(--success-bg);
            color: var(--success-text);
            border: 1px solid var(--success-border);
        }}

        .users-list {{
            display: flex;
            flex-wrap: wrap;
            gap: 0.75rem;
            align-items: center;
        }}

        .user-chip {{
            display: inline-flex;
            align-items: center;
            gap: 0.5rem;
            padding: 0.4rem 0.85rem;
            border-radius: 0.5rem;
            background-color: var(--card-secondary);
            border: 1px solid var(--border-color);
            font-size: 0.85rem;
            transition: all 0.15s ease;
        }}

        .user-status-dot {{
            width: 8px;
            height: 8px;
            border-radius: 50%;
            flex-shrink: 0;
        }}

        .dot-online {{
            background-color: #10B981;
            box-shadow: 0 0 0 2px rgba(16, 185, 129, 0.25);
        }}

        .dot-offline {{
            background-color: #94A3B8;
        }}

        .user-name {{
            font-weight: 600;
            color: var(--text-primary);
        }}

        .user-time {{
            font-size: 0.75rem;
            color: var(--text-secondary);
        }}

        .no-users-msg {{
            font-size: 0.85rem;
            color: var(--text-secondary);
            font-style: italic;
        }}

        /* Informational Lock Banner */
        .info-banner {{
            display: flex;
            align-items: flex-start;
            gap: 0.85rem;
            background-color: var(--brand-blue-light);
            border: 1px solid #BFDBFE;
            border-left: 4px solid var(--brand-blue);
            border-radius: 0.5rem;
            padding: 1rem 1.25rem;
            margin-bottom: 1.75rem;
            color: #1E3A8A;
            font-size: 0.875rem;
            line-height: 1.5;
            box-shadow: var(--shadow-sm);
        }}

        .info-banner svg {{
            flex-shrink: 0;
            width: 20px;
            height: 20px;
            color: var(--brand-blue);
            margin-top: 0.1rem;
        }}

        .info-banner-content strong {{
            color: #172554;
        }}

        /* Results Panel */
        .results-panel {{
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-left: 4px solid var(--brand-blue);
            border-radius: 0.75rem;
            padding: 1.25rem 1.5rem;
            margin-bottom: 2rem;
            box-shadow: var(--shadow-sm);
            animation: fadeIn 0.3s ease;
        }}

        @keyframes fadeIn {{
            from {{ opacity: 0; transform: translateY(-6px); }}
            to {{ opacity: 1; transform: translateY(0); }}
        }}

        .results-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 0.85rem;
        }}

        .results-title {{
            font-weight: 700;
            font-size: 0.95rem;
            color: var(--text-primary);
        }}

        .results-list {{
            list-style: none;
            display: flex;
            flex-direction: column;
            gap: 0.5rem;
            font-size: 0.875rem;
        }}

        .result-item {{
            padding: 0.65rem 0.85rem;
            border-radius: 0.375rem;
            background-color: var(--card-secondary);
            border: 1px solid var(--border-color);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }}

        /* Table Card */
        .table-card {{
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            overflow: hidden;
            box-shadow: var(--shadow-sm);
        }}

        .table-header {{
            padding: 1.25rem 1.5rem;
            border-bottom: 1px solid var(--border-color);
            background-color: var(--card-bg);
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}

        .table-header h2 {{
            font-size: 1.1rem;
            font-weight: 700;
            color: var(--text-primary);
        }}

        .table-responsive {{
            overflow-x: auto;
        }}

        table {{
            width: 100%;
            border-collapse: collapse;
            text-align: left;
        }}

        th {{
            background-color: var(--card-secondary);
            color: var(--text-secondary);
            font-size: 0.75rem;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            font-weight: 700;
            padding: 0.85rem 1.25rem;
            border-bottom: 1px solid var(--border-color);
        }}

        td {{
            padding: 1rem 1.25rem;
            border-bottom: 1px solid var(--border-color);
            font-size: 0.875rem;
            color: var(--text-primary);
            vertical-align: middle;
        }}

        tr:last-child td {{
            border-bottom: none;
        }}

        tr:hover td {{
            background-color: #F8FAFC;
        }}

        .badge-type {{
            display: inline-block;
            padding: 0.25rem 0.6rem;
            font-size: 0.75rem;
            font-weight: 700;
            border-radius: 0.375rem;
            text-transform: uppercase;
            background-color: var(--badge-pill-bg);
            border: 1px solid var(--badge-pill-border);
            color: var(--badge-pill-text);
        }}

        .status-pill {{
            display: inline-flex;
            flex-direction: column;
            gap: 0.25rem;
        }}

        .badge-status {{
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            padding: 0.3rem 0.65rem;
            font-size: 0.75rem;
            font-weight: 600;
            border-radius: 9999px;
            width: fit-content;
        }}

        .badge-ready {{
            background-color: var(--success-bg);
            color: var(--success-text);
            border: 1px solid var(--success-border);
        }}

        .badge-attention {{
            background-color: var(--danger-bg);
            color: var(--danger-text);
            border: 1px solid var(--danger-border);
        }}

        .unresolved-hint {{
            font-size: 0.75rem;
            color: var(--danger-text);
            font-weight: 500;
        }}

        .empty-state {{
            padding: 4rem 1.5rem;
            text-align: center;
            color: var(--text-secondary);
        }}

        .empty-state svg {{
            width: 48px;
            height: 48px;
            margin-bottom: 1rem;
            color: var(--brand-blue);
            opacity: 0.4;
        }}

        .empty-state h3 {{
            color: var(--text-primary);
            font-size: 1.15rem;
            font-weight: 700;
            margin-bottom: 0.35rem;
        }}

        @media (max-width: 768px) {{
            body {{
                padding: 1rem;
            }}
            header {{
                flex-direction: column;
                align-items: flex-start;
                padding: 1.25rem;
            }}
            .header-left {{
                flex-direction: column;
                align-items: flex-start;
                gap: 0.75rem;
            }}
            .header-divider {{
                display: none;
            }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <div class="header-left">
                <img src="data:image/png;base64,{logo_b64}" alt="Chicago Bifold Logo" class="brand-logo" />
                <div class="header-divider"></div>
                <div class="header-title">
                    <h1>Access Hub — Sync Dashboard</h1>
                    <p>Pending Offline Inventory Queue &amp; Microsoft Access Sync Engine</p>
                </div>
            </div>
            <form method="POST" action="/api/sync-all">
                <button type="submit" id="btn-sync-all" class="btn btn-primary" {{% if ready_count == 0 %}}disabled{{% endif %}}>
                    <svg width="16" height="16" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                    </svg>
                    <span id="btn-sync-text">Sync All Ready ({{{{ ready_count }}}})</span>
                </button>
            </form>
        </header>

        <div id="lock-banner-container">
            {{% if lock_info and lock_info.locked %}}
            <div class="info-banner">
                <svg fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
                <div class="info-banner-content">
                    <strong>Note:</strong> The Access database is currently open{{% if lock_info.users %}} (by: {{{{ lock_info.users | join(', ') }}}}){{% endif %}}. Syncing usually still works normally, but if a sync fails due to a lock, close Access and retry.
                </div>
            </div>
            {{% endif %}}
        </div>

        <!-- Summary KPI Bar -->
        <div class="stats-grid">
            <div class="stat-card stat-total">
                <span class="stat-label">Total Pending</span>
                <span class="stat-value" id="total-pending-val">{{{{ total_pending }}}}</span>
            </div>
            <div class="stat-card stat-ready">
                <span class="stat-label">Ready to Sync</span>
                <span class="stat-value" id="ready-count-val">{{{{ ready_count }}}}</span>
            </div>
            <div class="stat-card stat-attention">
                <span class="stat-label">Needs Attention</span>
                <span class="stat-value" id="attention-count-val">{{{{ attention_count }}}}</span>
            </div>
        </div>

        <!-- Connected Workers Presence Panel -->
        <div class="connected-users-card">
            <div class="connected-users-header">
                <div class="connected-users-title">
                    <svg width="18" height="18" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
                    </svg>
                    <span>Connected Workers</span>
                </div>
                <span class="online-badge" id="online-count-badge">
                    {{{{ connected_users | selectattr('online') | list | length if connected_users else 0 }}}} Active
                </span>
            </div>
            <div class="users-list" id="connected-users-list">
                {{% if connected_users and connected_users | length > 0 %}}
                    {{% for user in connected_users %}}
                    <div class="user-chip">
                        <span class="user-status-dot {{% if user.online %}}dot-online{{% else %}}dot-offline{{% endif %}}"></span>
                        <span class="user-name">{{{{ user.employee_name }}}}</span>
                        <span class="user-time">{{% if user.online %}}Active now{{% else %}}Offline{{% endif %}}</span>
                    </div>
                    {{% endfor %}}
                {{% else %}}
                    <span class="no-users-msg">No worker presence recorded yet. Workers will appear here as they use the inventory app.</span>
                {{% endif %}}
            </div>
        </div>

        <!-- Last Sync Run Results Panel (if available) -->
        {{% if sync_results %}}
        <div class="results-panel">
            <div class="results-header">
                <div class="results-title">
                    ⚡ Last Sync Run: {{{{ sync_results.succeeded }}}} Succeeded, {{{{ sync_results.failed }}}} Failed
                </div>
            </div>
            <ul class="results-list">
                {{% for res in sync_results.results %}}
                <li class="result-item">
                    <span><strong>Queue #{{{{ res.queue_id }}}}</strong> ({{{{ res.transaction_type }}}})</span>
                    {{% if res.success %}}
                        <span style="color: var(--success-text); font-weight: 600;">✓ Synced Successfully</span>
                    {{% else %}}
                        <span style="color: var(--danger-text); font-weight: 600;">✕ Failed: {{{{ res.detail.reason if res.detail.reason else res.detail.error }}}}</span>
                    {{% endif %}}
                </li>
                {{% endfor %}}
            </ul>
        </div>
        {{% endif %}}

        <!-- Pending Transactions Table -->
        <div class="table-card">
            <div class="table-header">
                <h2 id="table-title">Pending Transactions ({{{{ total_pending }}}})</h2>
            </div>
            <div id="table-container">
                {{% if total_pending > 0 %}}
                <div class="table-responsive">
                    <table>
                        <thead>
                            <tr>
                                <th>ID</th>
                                <th>Type</th>
                                <th>Employee</th>
                                <th>Created At</th>
                                <th>Payload Summary</th>
                                <th>Sync Status</th>
                            </tr>
                        </thead>
                        <tbody id="transaction-rows">
                            {{% for item in items %}}
                            <tr>
                                <td><strong>#{{{{ item.id }}}}</strong></td>
                                <td><span class="badge-type">{{{{ item.transaction_type }}}}</span></td>
                                <td>{{{{ item.employee_name }}}}</td>
                                <td>{{{{ item.created_at_formatted }}}}</td>
                                <td>{{{{ item.payload_summary }}}}</td>
                                <td>
                                    <div class="status-pill">
                                        {{% if item.preview.would_succeed %}}
                                            <span class="badge-status badge-ready">
                                                ● Ready to sync
                                            </span>
                                        {{% else %}}
                                            <span class="badge-status badge-attention">
                                                ▲ Needs attention
                                            </span>
                                            {{% if item.preview.unresolved_fields %}}
                                            <span class="unresolved-hint">
                                                Missing: {{{{ item.preview.unresolved_fields | join(', ') }}}}
                                            </span>
                                            {{% endif %}}
                                        {{% endif %}}
                                    </div>
                                </td>
                            </tr>
                            {{% endfor %}}
                        </tbody>
                    </table>
                </div>
                {{% else %}}
                <div class="empty-state">
                    <svg fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="1.5">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                    <h3>All Caught Up!</h3>
                    <p>There are no pending offline transactions waiting to sync.</p>
                </div>
                {{% endif %}}
            </div>
        </div>
    </div>

    <!-- Real-time Polling Script -->
    <script>
        function escapeHtml(str) {{
            if (!str) return '';
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#039;');
        }}

        function formatRelativeTime(isoStr, isOnline) {{
            if (isOnline) return 'Active now';
            if (!isoStr) return 'Inactive';
            try {{
                const lastSeen = new Date(isoStr);
                const now = new Date();
                const diffMs = now - lastSeen;
                const diffSec = Math.max(0, Math.floor(diffMs / 1000));
                if (diffSec < 45) return 'Active now';
                if (diffSec < 60) return `Active ${{diffSec}}s ago`;
                const diffMin = Math.floor(diffSec / 60);
                if (diffMin < 60) return `Active ${{diffMin}}m ago`;
                const diffHours = Math.floor(diffMin / 60);
                if (diffHours < 24) return `Active ${{diffHours}}h ago`;
                const diffDays = Math.floor(diffHours / 24);
                return `Active ${{diffDays}}d ago`;
            }} catch (e) {{
                return 'Inactive';
            }}
        }}

        function updateDashboardUI(data) {{
            if (!data) return;

            // 1. Update KPI Values & Title
            const totalPendingEl = document.getElementById('total-pending-val');
            const readyCountEl = document.getElementById('ready-count-val');
            const attentionCountEl = document.getElementById('attention-count-val');
            const tableTitleEl = document.getElementById('table-title');
            const syncBtnEl = document.getElementById('btn-sync-all');
            const syncTextEl = document.getElementById('btn-sync-text');

            if (totalPendingEl) totalPendingEl.textContent = data.total_pending;
            if (readyCountEl) readyCountEl.textContent = data.ready_count;
            if (attentionCountEl) attentionCountEl.textContent = data.attention_count;
            if (tableTitleEl) tableTitleEl.textContent = `Pending Transactions (${{data.total_pending}})`;

            if (syncBtnEl && syncTextEl) {{
                syncBtnEl.disabled = data.ready_count === 0;
                syncTextEl.textContent = `Sync All Ready (${{data.ready_count}})`;
            }}

            // 2. Update Access Lock Banner
            const lockContainer = document.getElementById('lock-banner-container');
            if (lockContainer) {{
                if (data.lock_info && data.lock_info.locked) {{
                    const users = (data.lock_info.users && data.lock_info.users.length)
                        ? ` (by: ${{data.lock_info.users.join(', ')}})`
                        : '';
                    lockContainer.innerHTML = `
                        <div class="info-banner">
                            <svg fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                                <path stroke-linecap="round" stroke-linejoin="round" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                            </svg>
                            <div class="info-banner-content">
                                <strong>Note:</strong> The Access database is currently open${{escapeHtml(users)}}. Syncing usually still works normally, but if a sync fails due to a lock, close Access and retry.
                            </div>
                        </div>
                    `;
                }} else {{
                    lockContainer.innerHTML = '';
                }}
            }}

            // 3. Update Connected Users Panel
            const usersListEl = document.getElementById('connected-users-list');
            const onlineBadgeEl = document.getElementById('online-count-badge');
            if (usersListEl && data.connected_users) {{
                const onlineCount = data.connected_users.filter(u => u.online).length;
                if (onlineBadgeEl) {{
                    onlineBadgeEl.textContent = `${{onlineCount}} Active`;
                }}

                if (data.connected_users.length === 0) {{
                    usersListEl.innerHTML = `<span class="no-users-msg">No worker presence recorded yet. Workers will appear here as they use the inventory app.</span>`;
                }} else {{
                    let usersHtml = '';
                    for (const user of data.connected_users) {{
                        const isOnline = !!user.online;
                        const relTime = formatRelativeTime(user.last_seen, isOnline);
                        const dotClass = isOnline ? 'dot-online' : 'dot-offline';
                        usersHtml += `
                            <div class="user-chip">
                                <span class="user-status-dot ${{dotClass}}"></span>
                                <span class="user-name">${{escapeHtml(user.employee_name)}}</span>
                                <span class="user-time">${{escapeHtml(relTime)}}</span>
                            </div>
                        `;
                    }}
                    usersListEl.innerHTML = usersHtml;
                }}
            }}

            // 4. Update Table / Empty state
            const tableContainer = document.getElementById('table-container');
            if (tableContainer) {{
                if (!data.items || data.items.length === 0) {{
                    tableContainer.innerHTML = `
                        <div class="empty-state">
                            <svg fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="1.5">
                                <path stroke-linecap="round" stroke-linejoin="round" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                            </svg>
                            <h3>All Caught Up!</h3>
                            <p>There are no pending offline transactions waiting to sync.</p>
                        </div>
                    `;
                }} else {{
                    let rowsHtml = '';
                    for (const item of data.items) {{
                        const isReady = item.preview && item.preview.would_succeed;
                        const unresolved = (item.preview && item.preview.unresolved_fields && item.preview.unresolved_fields.length > 0)
                            ? `<span class="unresolved-hint">Missing: ${{escapeHtml(item.preview.unresolved_fields.join(', '))}}</span>`
                            : '';

                        const statusHtml = isReady
                            ? `<span class="badge-status badge-ready">● Ready to sync</span>`
                            : `<span class="badge-status badge-attention">▲ Needs attention</span>${{unresolved}}`;

                        rowsHtml += `
                            <tr>
                                <td><strong>#${{escapeHtml(String(item.id))}}</strong></td>
                                <td><span class="badge-type">${{escapeHtml(item.transaction_type)}}</span></td>
                                <td>${{escapeHtml(item.employee_name || '')}}</td>
                                <td>${{escapeHtml(item.created_at_formatted || '')}}</td>
                                <td>${{escapeHtml(item.payload_summary || '')}}</td>
                                <td>
                                    <div class="status-pill">
                                        ${{statusHtml}}
                                    </div>
                                </td>
                            </tr>
                        `;
                    }}

                    tableContainer.innerHTML = `
                        <div class="table-responsive">
                            <table>
                                <thead>
                                    <tr>
                                        <th>ID</th>
                                        <th>Type</th>
                                        <th>Employee</th>
                                        <th>Created At</th>
                                        <th>Payload Summary</th>
                                        <th>Sync Status</th>
                                    </tr>
                                </thead>
                                <tbody id="transaction-rows">
                                    ${{rowsHtml}}
                                </tbody>
                            </table>
                        </div>
                    `;
                }}
            }}
        }}

        let isPolling = false;
        async function pollDashboardData() {{
            if (isPolling) return;
            isPolling = true;
            try {{
                const res = await fetch('/api/dashboard-data');
                if (res.ok) {{
                    const data = await res.json();
                    updateDashboardUI(data);
                }}
            }} catch (err) {{
                console.error('Polling /api/dashboard-data failed:', err);
            }} finally {{
                isPolling = false;
            }}
        }}

        // Poll every 6 seconds
        setInterval(pollDashboardData, 6000);
    </script>
</body>
</html>
"""

target_path = r'd:\project\Inventory App_Offline_HUB\access-hub\templates\dashboard.html'
with open(target_path, 'w', encoding='utf-8') as f:
    f.write(template_content)

print(f'Successfully wrote updated dashboard.html ({len(template_content)} bytes)')
