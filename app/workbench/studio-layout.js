    function switchTopView(view) {
      const views = ['workspace', 'upstream', 'langfuse'];
      const activeCls = 'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs sm:text-sm font-semibold transition-all cursor-pointer whitespace-nowrap bg-white dark:bg-zinc-800 text-indigo-600 dark:text-white shadow-xs';
      const inactiveCls = 'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs sm:text-sm font-semibold transition-all cursor-pointer whitespace-nowrap text-zinc-500 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-200';

      views.forEach(v => {
        const el = document.getElementById(`view-${v}`);
        const btn = document.getElementById(`top-btn-${v}`);
        if (v === view) {
          el.classList.remove('hidden'); el.classList.add('flex');
          btn.className = activeCls;
        } else {
          el.classList.add('hidden'); el.classList.remove('flex');
          btn.className = inactiveCls;
        }
      });

      if (view === 'langfuse') switchLfTab(currentLfTab);
      const hash = {workspace: 'reports', upstream: 'tasks', langfuse: 'evaluation'}[view];
      if (location.hash !== '#' + hash) history.replaceState(null, '', '#' + hash);
      refreshIcons();
    }

    function switchLfTab(tab) {
      currentLfTab = tab;
      ['dashboard', 'traces', 'experiments', 'prompts'].forEach(t => {
        document.getElementById(`lftab-${t}`).classList.toggle('hidden', t !== tab);
      });
      document.querySelectorAll('.lftab-btn').forEach(btn => {
        const active = btn.getAttribute('data-lftab') === tab;
        btn.className = active
          ? 'lftab-btn flex items-center gap-1.5 px-3.5 py-2.5 text-sm font-semibold border-b-2 border-indigo-500 text-indigo-600 dark:text-indigo-400 transition cursor-pointer whitespace-nowrap'
          : 'lftab-btn flex items-center gap-1.5 px-3.5 py-2.5 text-sm font-medium border-b-2 border-transparent text-zinc-500 dark:text-zinc-400 hover:text-zinc-800 dark:hover:text-zinc-200 transition cursor-pointer whitespace-nowrap';
      });
      if (tab === 'dashboard' || tab === 'traces') void loadLfTraces();
      if (tab === 'experiments') void enterStudioEvaluation();
      if (tab === 'prompts') void loadAgentDefinition();
    }

    function toggleTheme() {
      document.documentElement.classList.toggle('dark');
      if (!document.getElementById('lftab-dashboard').classList.contains('hidden')) {
        renderTraceOverview();
      }

    }

    // ==================== 2-STEP REPORT + VERSION MODAL ====================
    async function openReportModal() {
      if (activeTurn || restoringReport) return;
      modalTempReportId = activeReportId;
      const list = document.getElementById('report-modal-list');
      list.textContent = '正在读取报告…';
      document.getElementById('modal-step2-box').classList.add('hidden');
      document.getElementById('btn-modal-confirm').disabled = true;
      document.getElementById('btn-modal-detach').classList.toggle('hidden', !activeReportId);
      document.getElementById('report-modal-backdrop').classList.remove('hidden');
      const modal = document.getElementById('report-modal');
      modal.classList.remove('hidden'); modal.classList.add('flex');
      refreshIcons();
      try {
        reportsStore = (await studioRequest('/report/sessions')).map(reportItem);
        renderModalReportList();
        if (modalTempReportId) await selectModalReport(modalTempReportId, activeVersionId);
      } catch (error) { list.textContent = error.message; }
    }

    function renderModalReportList() {
      const list = document.getElementById('report-modal-list');
      list.innerHTML = reportsStore.map((r, index) => {
        const isSelected = r.id === modalTempReportId;
        return `
          <button onclick="selectModalReport(reportsStore[${index}].id)" class="w-full text-left p-3.5 rounded-xl border transition cursor-pointer flex items-start justify-between gap-3 ${
            isSelected
              ? 'bg-indigo-500/10 border-indigo-500 ring-1 ring-indigo-500/40'
              : 'bg-zinc-50/70 dark:bg-[#17171d] border-zinc-200 dark:border-zinc-800 hover:border-indigo-500/40'
          }">
            <div class="min-w-0">
              <div class="text-sm font-semibold text-zinc-900 dark:text-zinc-100 truncate">${escapeHtml(r.title)}</div>
              <div class="flex items-center gap-3 mt-1 text-[11px] font-mono text-zinc-500 dark:text-zinc-400">
                <span>单号: ${escapeHtml(r.detectionId)}</span>
                <span>更新: ${escapeHtml(r.updatedAt)}</span>
              </div>
            </div>
            <span class="px-2 py-0.5 rounded-md text-[11px] font-mono bg-zinc-200/70 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 shrink-0">
              最新 v${r.latest}
            </span>
          </button>
        `;
      }).join('');

      const step2 = document.getElementById('modal-step2-box');
      const confirmBtn = document.getElementById('btn-modal-confirm');
      if (!reportsStore.length) list.textContent = '暂无报告，请先通过检测任务生成报告。';
      if (modalTempReportId) {
        const rep = reportsStore.find(r => r.id === modalTempReportId);
        if (rep?.versions.length) {
          step2.classList.remove('hidden');
          const verSel = document.getElementById('modal-version-select');
          verSel.innerHTML = [...rep.versions].reverse().map(v => `<option value="${v.version_id}">${v.version_id} — ${escapeHtml(v.summary)} (${v.time})</option>`).join('');
          if (confirmBtn) confirmBtn.disabled = false;
          return;
        }
      }
      step2.classList.add('hidden');
      confirmBtn.disabled = true;
    }

    async function selectModalReport(id, preferred) {
      modalTempReportId = id;
      const report = reportsStore.find(item => item.id === id);
      renderModalReportList();
      if (!report) return;
      try {
        await loadVersions(report);
        if (modalTempReportId !== id) return;
        renderModalReportList();
        if (preferred) document.getElementById('modal-version-select').value = preferred;
      } catch (error) { showToast(error.message); }
    }

    async function confirmModalSelection() {
      const id = modalTempReportId;
      if (!id || activeTurn || restoringReport) return;
      try {
        await mountReport(id, document.getElementById('modal-version-select').value);
        closeReportModal();
      } catch (error) { showToast(error.message); }
    }

    function closeReportModal() {
      document.getElementById('report-modal-backdrop').classList.add('hidden');
      const modal = document.getElementById('report-modal');
      modal.classList.add('hidden'); modal.classList.remove('flex');
    }

    function detachReport() {
      if (!activeReportId || activeTurn || reportMounting || restoringReport) return;
      activeReportId = null; activeVersionId = null;
      updateChatLayout();
      showToast('已关闭画布，返回纯对话');
    }

    function updateChatLayout(flash = false) {
      const reportPane = document.getElementById('chat-report-pane');
      const chatPane = document.getElementById('chat-main-pane');
      const inner = document.getElementById('chat-inner-container');
      const pill = document.getElementById('chat-attached-pill');
      const input = document.getElementById('chat-input');

      if (activeReportId) {
        reportPane.classList.remove('hidden'); reportPane.classList.add('flex');
        chatPane.classList.remove('flex-1'); chatPane.classList.add('lg:w-[45%]', 'w-full');
        inner.classList.remove('max-w-3xl');
        pill.classList.remove('hidden'); pill.classList.add('sm:inline-flex');
        input.placeholder = '针对左侧报告提问，或直接下达修改指令...';
        renderCanvasContent(flash);
      } else {
        reportPane.classList.add('hidden'); reportPane.classList.remove('flex');
        chatPane.classList.add('flex-1'); chatPane.classList.remove('lg:w-[45%]');
        inner.classList.add('max-w-3xl');
        pill.classList.add('hidden'); pill.classList.remove('sm:inline-flex');
        input.placeholder = '输入你的问题，或点击右上角「📄 选择报告」挂载检测报告...';
      }
      renderQuickPromptChips();
      refreshIcons();
    }

    function renderCanvasContent(flash = false) {
      const rep = reportsStore.find(r => r.id === activeReportId);
      if (!rep) return;

      document.getElementById('canvas-report-title').textContent = rep.title;
      const verSel = document.getElementById('canvas-version-select');
      verSel.innerHTML = rep.versions.map(v => `<option value="${v.version_id}" ${v.version_id === activeVersionId ? 'selected' : ''}>${v.version_id} (${escapeHtml(v.summary.slice(0, 12))})</option>`).join('');

      const ver = rep.versions.find(v => v.version_id === activeVersionId) || rep.versions[rep.versions.length - 1];
      activeVersionId = ver.version_id;
      document.getElementById('canvas-restore').classList.toggle('hidden', activeVersionId === 'v' + rep.latest);
      document.getElementById('canvas-version-meta').textContent = `${ver.version_id} · ${ver.time}`;
      document.getElementById('canvas-change-summary').textContent = ver.summary;
      document.getElementById('chat-attached-pill').textContent =
        rep.detectionId + ' · ' + ver.version_id + (ver.version_id === 'v' + rep.latest ? '' : ' · 历史版本');
      document.getElementById('canvas-markdown-body').innerHTML = renderMarkdown(ver.content || '');

      document.getElementById('canvas-evidence-list').innerHTML = (ver.evidence || []).map(e => `
        <div class="p-3.5 flex items-start justify-between gap-3">
          <div class="space-y-1">
            <span class="px-1.5 py-0.5 font-mono text-[10px] rounded bg-indigo-500/10 text-indigo-600 dark:text-indigo-300 border border-indigo-500/20">${escapeHtml(e.code)}</span>
            <p class="text-zinc-600 dark:text-zinc-300 leading-relaxed">${escapeHtml(e.snippet)}</p>
          </div>
          <span class="font-mono text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 shrink-0">已核验</span>
        </div>
      `).join('') || '暂无已核验引用。';

      if (flash) {
        const card = document.getElementById('canvas-report-card');
        card.classList.remove('canvas-flash'); void card.offsetWidth; card.classList.add('canvas-flash');
      }
    }

    async function onCanvasVersionChange(version) {
      if (activeTurn || restoringReport) return;
      const report = reportsStore.find(item => item.id === activeReportId);
      try { await mountReport(report.id, version); }
      catch (error) { renderCanvasContent(); showToast(error.message); }
    }

    // ==================== CHAT & IMPLICIT TOOL CALLING ====================
    function renderQuickPromptChips() {
      const container = document.getElementById('chat-quick-chips');
      const report = reportsStore.find(item => item.id === activeReportId);
      const chips = report ? [
        { label: '查看处置依据', text: '这份报告的处置建议有哪些依据？' },
        ...(activeVersionId === 'v' + report.latest ? [
          { label: '修改处置建议', text: '把处置建议写得更审慎，保留事实和原有依据。' }
        ] : [])
      ] : [
        { label: '选择报告', action: 'openModal' },
        { label: '查询 W-21', text: 'W-21 的处置结果是什么？' }
      ];
      container.innerHTML = chips.map((c, i) => `
        <button onclick="handleQuickChip(${i})" class="text-[11px] px-2.5 py-1 rounded-full bg-zinc-100 dark:bg-zinc-900 hover:bg-indigo-500/15 hover:text-indigo-600 dark:hover:text-indigo-300 text-zinc-600 dark:text-zinc-300 border border-zinc-200 dark:border-zinc-800 transition cursor-pointer">
          ${escapeHtml(c.label)}
        </button>
      `).join('');
      container._chips = chips;
    }

    function handleQuickChip(i) {
      const chip = (document.getElementById('chat-quick-chips')._chips || [])[i];
      if (!chip) return;
      if (chip.action === 'openModal') { openReportModal(); return; }
      document.getElementById('chat-input').value = chip.text;
      sendChatMessage();
    }

    function renderChatMessages() {
      const feed = document.getElementById('chat-messages');
      feed.innerHTML = chatMessages.map(m => {
        if (m.role === 'user') {
          return `<div class="flex justify-end"><div class="max-w-[85%] px-4 py-2.5 rounded-2xl rounded-tr-sm bg-indigo-600 text-white text-xs sm:text-sm leading-relaxed">${escapeHtml(m.content)}</div></div>`;
        }
        const toolsHtml = (m.tools && m.tools.length) ? `
          <details class="mb-2 rounded-lg bg-white dark:bg-[#09090b] border border-zinc-200 dark:border-zinc-800 text-[11px]" open>
            <summary class="px-2.5 py-1.5 cursor-pointer font-mono text-zinc-500 dark:text-zinc-400 flex items-center justify-between">
              <span>工具调用 (${m.tools.length})</span>
            </summary>
            <div class="px-2.5 pb-2 pt-1 space-y-1 font-mono border-t border-zinc-200/70 dark:border-zinc-800/70">
              ${m.tools.map(t => `<div class="flex items-center gap-1.5"><span class="px-1.5 py-0.5 rounded ${t.name === 'update_report' ? 'bg-amber-500/15 text-amber-600 dark:text-amber-300' : 'bg-indigo-500/15 text-indigo-600 dark:text-indigo-300'}">${escapeHtml(t.name)}</span><span class="text-zinc-500 dark:text-zinc-400 truncate">${escapeHtml(t.detail)}</span></div>`).join('')}
            </div>
          </details>` : '';
        return `<div class="flex justify-start"><div class="max-w-[92%] bg-zinc-50 dark:bg-[#131318] border border-zinc-200 dark:border-zinc-800 rounded-2xl rounded-tl-sm p-3.5">${toolsHtml}${m.traceId && /^[a-f0-9]{32}$/i.test(m.traceId) ? `<button class="text-indigo-500 text-xs mb-2" onclick="openLfDrawer('${m.traceId}')">查看追踪</button>` : ''}<div class="md-prose text-xs sm:text-sm">${m.loading ? '<span class="text-zinc-400 animate-pulse">' + escapeHtml(m.loading) + '</span>' : renderMarkdown(m.content)}</div></div></div>`;
      }).join('');
      feed.scrollTop = feed.scrollHeight;
    }

    function escapeHtml(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
    function showToast(msg) {
      const c = document.getElementById('toast-container');
      const el = document.createElement('div');
      el.className = 'toast-in pointer-events-auto px-3.5 py-2.5 rounded-xl bg-zinc-900 dark:bg-zinc-100 text-zinc-100 dark:text-zinc-900 text-xs font-medium shadow-lg border border-zinc-700 dark:border-zinc-300 flex items-center gap-2';
      el.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-indigo-500"></span><span>${escapeHtml(msg)}</span>`;
      c.appendChild(el);
      setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity 0.2s'; setTimeout(() => el.remove(), 200); }, 2400);
    }
