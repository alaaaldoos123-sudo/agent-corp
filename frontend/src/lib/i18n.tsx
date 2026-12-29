import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export type Language = "en" | "ar";

const STORAGE_KEY = "agentcorp_lang";

type Dictionary = Record<string, string>;

const EN: Dictionary = {
  "app.subtitle": "Virtual AI Software Company · Local-First Orchestrator",
  "app.refresh": "Refresh",
  "app.connecting": "Connecting…",
  "app.online": "Backend Online",
  "app.active": "Active",
  "app.offline": "Backend Offline",
  "app.backend_unavailable": "Backend unavailable",
  "nav.office": "Virtual Office",
  "nav.studio": "Company Studio",
  "nav.analytics": "Analytics",
  "nav.connections": "Connections",
  "nav.test": "Test & Verify",
  "nav.blueprint": "Company Blueprint",

  "office.project_folder": "Project Folder",
  "office.no_workspace": "No project registered yet. Add a local WSL folder to begin.",
  "office.preview_files": "Preview Files",
  "office.refresh_files": "Refresh Files",
  "office.remove": "Remove",
  "office.add_folder": "+ Add Project Folder",
  "office.launch_title": "Launch Team Mission",
  "office.launch_subtitle_orchestrated":
    "Atlas (Tech Lead) inspects the workspace, splits sub-tasks across specialists in parallel, and writes one Executive Summary.",
  "office.launch_subtitle_direct":
    "Select 1 employee or multiple employees to run in parallel using their bound Account Pools.",
  "office.strategy_orchestrated": "Auto-Orchestrate (Tech Lead)",
  "office.strategy_direct": "Direct Parallel",
  "office.mode_read_only": "Read-Only Audit",
  "office.mode_safe_review": "Safe Review (Propose Diffs)",
  "office.mode_desc_safe":
    "Safe Review: file edits are staged as diffs — nothing writes to disk until you approve.",
  "office.mode_desc_readonly":
    "Read-Only Audit: agents can inspect and search files, but cannot propose writes.",
  "office.prompt_placeholder_orchestrated":
    "Describe your high-level goal (Atlas will inspect the repo, delegate to specialists, and synthesize results)…",
  "office.prompt_placeholder_direct":
    "What should the team inspect, review, design, or propose?",
  "office.specialists_optional":
    "Optional: pick specific specialists to limit Atlas's delegation, or leave unselected for full team access.",
  "office.launching": "Launching…",
  "office.launch_orchestrated": "Launch Auto-Orchestrated Mission",
  "office.launch_direct_single": "Launch Mission",
  "office.launch_direct_multi": "Launch {n} Agents in Parallel",
  "office.recent_missions": "Recent Missions",
  "office.pending_diffs": "{n} pending diff(s)",
  "office.cancel_mission": "Cancel Mission",
  "office.live_stream": "Live Stream",
  "office.polling_fallback": "Polling",
  "office.phase_planning": "Planning",
  "office.phase_running_specialists": "Specialists Running",
  "office.phase_synthesizing": "Synthesizing",
  "office.phase_done": "Done",
  "office.exec_summary": "Executive Summary",
  "office.delegation_plan": "Delegation Plan",
  "office.fallback_badge": "Fallback Plan",
  "office.focus_files": "Focus files",
  "office.assigned_task": "Assigned Sub-Task",
  "office.final_output": "Final Output",
  "office.step_timeline": "Step Timeline",
  "office.pool": "Pool",
  "office.steps": "Steps",
  "office.latency": "Latency",
  "office.accounts": "Accounts",
  "office.iteration": "Iteration",
  "office.thread": "Mission Thread",
  "office.followup_title": "Continue This Mission",
  "office.followup_placeholder":
    "Send a follow-up instruction (e.g., fix point #2 and tighten security on auth_flows.py)…",
  "office.followup_send": "Send Follow-Up",
  "office.followup_sending": "Sending…",
  "office.modal_add_ws_title": "Add Project Folder",
  "office.modal_close": "Close",
  "office.modal_cancel": "Cancel",
  "office.modal_project_name": "Project Name",
  "office.modal_wsl_path": "Absolute WSL Folder Path",
  "office.modal_desc": "Description (optional)",
  "office.modal_add_btn": "Add Folder",
  "office.modal_validating": "Validating…",
  "office.dismiss": "Dismiss",
  "office.copy": "Copy",
  "office.copied": "Copied",

  "diff.title": "Unified Batch Diff Review",
  "diff.conflict_warning": "Conflict detected on {n} file(s): select only one proposal per file before batch applying.",
  "diff.conflict_badge": "Conflict",
  "diff.apply_selected": "Apply Selected ({n})",
  "diff.apply_all_safe": "Apply All Safe ({n})",
  "diff.apply": "Apply to Disk",
  "diff.reject": "Reject",
  "diff.applying": "Applying…",
  "diff.verify_title": "Verify Workspace",
  "diff.verify_subtitle": "Run safe allow-listed checks after applying edits.",
  "diff.exit_code": "Exit",
  "diff.stdout": "Stdout",
  "diff.stderr": "Stderr",
  "diff.no_output": "(no output)",
  "diff.running_check": "Running…",

  "stage.lead_plan": "Lead Plan",
  "stage.specialist": "Specialist",
  "stage.lead_synthesis": "Synthesis",

  "status.queued": "queued",
  "status.running": "running",
  "status.completed": "completed",
  "status.partial": "partial",
  "status.failed": "failed",
  "status.cancelled": "cancelled",
  "status.pending": "pending",
  "status.applied": "applied",
  "status.rejected": "rejected",

  "test.title": "Test & Verify",
  "test.subtitle":
    "Send a quick message to any specific account or an entire pool to verify real responses, latency, and automatic failover.",
  "blueprint.title": "Company Blueprint",
  "connections.title": "Connections",

  "studio.title": "Company Studio",
  "studio.subtitle": "Create, edit, duplicate, and manage virtual employees and reusable engineering skills.",
  "studio.tab_employees": "Employees",
  "studio.tab_skills": "Skills",
  "studio.new_employee": "+ New Employee",
  "studio.new_skill": "+ New Skill",
  "studio.edit": "Edit",
  "studio.duplicate": "Duplicate",
  "studio.delete": "Delete",
  "studio.protected_planner": "Core planner is required by Auto-Orchestrator and cannot be deleted.",
  "studio.builtin": "Built-in",
  "studio.custom": "Custom",
  "studio.assigned_pool": "Assigned Pool",
  "studio.model_override": "Model Override",
  "studio.max_steps": "Max Steps",
  "studio.save_binding": "Save Binding",
  "studio.saving": "Saving…",
  "studio.saved": "Saved ✓",
  "studio.view_prompt": "View Prompt",
  "studio.hide_prompt": "Hide Prompt",
  "studio.view_checklist": "View Checklist",
  "studio.hide_checklist": "Hide Checklist",
  "studio.modal_new_employee": "New Virtual Employee",
  "studio.modal_edit_employee": "Edit Virtual Employee",
  "studio.modal_new_skill": "New Engineering Skill",
  "studio.modal_edit_skill": "Edit Engineering Skill",
  "studio.field_slug": "Slug (lowercase, digits, _ or -)",
  "studio.field_name": "Display Name",
  "studio.field_role": "Role / Title",
  "studio.field_department": "Department",
  "studio.field_description": "Short Description",
  "studio.field_instructions": "System Prompt / Instructions",
  "studio.field_skills": "Attached Skills",
  "studio.field_tags": "Tags (comma-separated)",
  "studio.field_checklist": "Markdown Guidelines / Checklist",
  "studio.save": "Save",
  "studio.create": "Create",
  "studio.cancel": "Cancel",
  "studio.confirm_delete_agent": "Delete employee '{name}' ({slug})?",
  "studio.confirm_delete_skill": "Delete skill '{name}' ({slug})?",

  "analytics.title": "Usage & Load-Balancing Analytics",
  "analytics.subtitle": "Live telemetry from SmartPoolRouter across accounts, pools, and virtual employees.",
  "analytics.window_24h": "24h",
  "analytics.window_7d": "7d",
  "analytics.window_all": "All",
  "analytics.reset_logs": "Reset Logs",
  "analytics.confirm_reset": "Clear all routing usage telemetry logs? Accounts and missions will not be affected.",
  "analytics.kpi_requests": "Total Requests",
  "analytics.kpi_success_rate": "Success Rate",
  "analytics.kpi_avg_latency": "Avg Latency",
  "analytics.kpi_failovers": "Failovers / Health",
  "analytics.health_counts": "{a} active · {c} cooldown · {e} expired",
  "analytics.account_load": "Account Load Distribution",
  "analytics.pool_breakdown": "Pool Distribution",
  "analytics.agent_activity": "Agent Activity",
  "analytics.recent_events": "Recent Routing Events",
  "analytics.requests": "req",
  "analytics.failovers": "failovers",
  "analytics.col_time": "Time",
  "analytics.col_outcome": "Outcome",
  "analytics.col_account": "Account",
  "analytics.col_pool": "Pool",
  "analytics.col_agent": "Agent",
  "analytics.col_latency": "Latency",
  "analytics.col_detail": "Detail",
  "analytics.empty_title": "No routing telemetry recorded yet",
  "analytics.empty_hint": "Run a mission in Virtual Office or send a message in Test & Verify to see live load distribution.",

  "models.pool_default": "Pool Default",
  "models.sync_models": "Sync Models",
  "models.sync_all": "Sync All",
  "models.sync_now": "Sync Accounts Now",
  "models.syncing": "Syncing…",
  "models.synced_count": "{n} models",
  "models.not_synced": "Not synced",
  "models.not_synced_yet": "Not synced yet",
  "models.auto_plan": "Auto: {tier}",
  "models.effort": "Reasoning Effort",
  "models.effort_none": "None",
  "models.effort_minimal": "Minimal",
  "models.effort_low": "Low",
  "models.effort_medium": "Medium",
  "models.effort_high": "High",
  "models.effort_xhigh": "Extra High",
  "models.effort_max": "Max",
  "models.custom_id": "Custom model ID",
  "models.apply_custom": "Use",
  "models.accounts_coverage": "{n}/{total} acct",
  "models.empty_pool_notice":
    "No synced models yet for this pool. Run Sync to detect real models unlocked by your accounts.",
  "models.source_live_api": "Live",
  "models.source_cli_probe": "Live CLI",
  "models.source_profile_cache": "Profile Cache",
  "models.source_unverified": "Unverified",
};

const AR: Dictionary = {
  "app.subtitle": "شركة برمجيات افتراضية بالذكاء الاصطناعي · منسق محلي",
  "app.refresh": "تحديث",
  "app.connecting": "جارٍ الاتصال…",
  "app.online": "الخادم متصل",
  "app.active": "نشط",
  "app.offline": "الخادم غير متصل",
  "app.backend_unavailable": "الخادم الخلفي غير متاح",
  "nav.office": "المكتب الافتراضي",
  "nav.studio": "استوديو الشركة",
  "nav.analytics": "الإحصائيات والحمل",
  "nav.connections": "الاتصالات",
  "nav.test": "الاختبار والتحقق",
  "nav.blueprint": "مخطط الشركة",

  "office.project_folder": "مجلد المشروع",
  "office.no_workspace": "لم تتم إضافة مشروع بعد. أضف مسار مجلد محلي داخل WSL للبدء.",
  "office.preview_files": "معاينة الملفات",
  "office.refresh_files": "تحديث الملفات",
  "office.remove": "إزالة",
  "office.add_folder": "+ إضافة مجلد مشروع",
  "office.launch_title": "إطلاق مهمة فريق",
  "office.launch_subtitle_orchestrated":
    "يقوم Atlas (قائد الفريق) بفحص المشروع وتوزيع المهام الفرعية بالتوازي على المختصين ثم كتابة ملخص تنفيذي موحد.",
  "office.launch_subtitle_direct":
    "اختر موظفاً واحداً أو عدة موظفين للتشغيل بالتوازي باستخدام تجمعات الحسابات المرتبطة بهم.",
  "office.strategy_orchestrated": "تنسيق تلقائي (قائد الفريق)",
  "office.strategy_direct": "توازي مباشر",
  "office.mode_read_only": "تدقيق للقراءة فقط",
  "office.mode_safe_review": "مراجعة آمنة (اقتراح تعديلات)",
  "office.mode_desc_safe":
    "المراجعة الآمنة: تُحفظ التعديلات كمقترحات Diff — لا يُكتب أي شيء على القرص قبل موافقتك.",
  "office.mode_desc_readonly":
    "القراءة فقط: يمكن للوكلاء فحص والبحث في الملفات دون اقتراح تعديلات.",
  "office.prompt_placeholder_orchestrated":
    "اكتب الهدف العام (سيفحص Atlas المشروع ويوزع المهام على المختصين ويدمج النتائج)…",
  "office.prompt_placeholder_direct":
    "ماذا تريد من الفريق أن يفحص أو يراجع أو يصمم أو يقترح؟",
  "office.specialists_optional":
    "اختياري: حدد مختصين معينين لتقييد التوزيع، أو اتركها دون تحديد لإتاحة كامل الفريق.",
  "office.launching": "جارٍ الإطلاق…",
  "office.launch_orchestrated": "إطلاق مهمة بتنسيق تلقائي",
  "office.launch_direct_single": "إطلاق المهمة",
  "office.launch_direct_multi": "إطلاق {n} وكلاء بالتوازي",
  "office.recent_missions": "المهام الأخيرة",
  "office.pending_diffs": "{n} تعديل بانتظار المراجعة",
  "office.cancel_mission": "إلغاء المهمة",
  "office.live_stream": "بث مباشر",
  "office.polling_fallback": "تحديث دوري",
  "office.phase_planning": "التخطيط",
  "office.phase_running_specialists": "تشغيل المختصين",
  "office.phase_synthesizing": "الدمج والملخص",
  "office.phase_done": "مكتمل",
  "office.exec_summary": "الملخص التنفيذي",
  "office.delegation_plan": "خطة توزيع المهام",
  "office.fallback_badge": "خطة احتياطية",
  "office.focus_files": "الملفات المستهدفة",
  "office.assigned_task": "المهمة الفرعية المسندة",
  "office.final_output": "التقرير النهائي",
  "office.step_timeline": "سجل الخطوات",
  "office.pool": "التجمع",
  "office.steps": "الخطوات",
  "office.latency": "الزمن",
  "office.accounts": "الحسابات",
  "office.iteration": "التكرار",
  "office.thread": "سلسلة المهمة",
  "office.followup_title": "متابعة هذه المهمة",
  "office.followup_placeholder":
    "أرسل تعليمات متابعة (مثال: أصلح النقطة الثانية وشدّد الأمان في auth_flows.py)…",
  "office.followup_send": "إرسال المتابعة",
  "office.followup_sending": "جارٍ الإرسال…",
  "office.modal_add_ws_title": "إضافة مجلد مشروع",
  "office.modal_close": "إغلاق",
  "office.modal_cancel": "إلغاء",
  "office.modal_project_name": "اسم المشروع",
  "office.modal_wsl_path": "المسار الكامل داخل WSL",
  "office.modal_desc": "الوصف (اختياري)",
  "office.modal_add_btn": "إضافة المجلد",
  "office.modal_validating": "جارٍ التحقق…",
  "office.dismiss": "إغلاق",
  "office.copy": "نسخ",
  "office.copied": "تم النسخ",

  "diff.title": "مراجعة التعديلات الموحدة (Batch Diff)",
  "diff.conflict_warning": "تم اكتشاف تعارض في {n} ملف(ات): اختر مقترحاً واحداً فقط لكل ملف قبل التطبيق الجماعي.",
  "diff.conflict_badge": "تعارض",
  "diff.apply_selected": "تطبيق المحدد ({n})",
  "diff.apply_all_safe": "تطبيق جميع الآمنة ({n})",
  "diff.apply": "تطبيق على القرص",
  "diff.reject": "رفض",
  "diff.applying": "جارٍ التطبيق…",
  "diff.verify_title": "التحقق من المشروع",
  "diff.verify_subtitle": "شغّل فحوصات آمنة مسموح بها بعد تطبيق التعديلات.",
  "diff.exit_code": "رمز الخروج",
  "diff.stdout": "المخرجات (stdout)",
  "diff.stderr": "الأخطاء (stderr)",
  "diff.no_output": "(لا توجد مخرجات)",
  "diff.running_check": "جارٍ الفحص…",

  "stage.lead_plan": "خطة القائد",
  "stage.specialist": "مختص",
  "stage.lead_synthesis": "الملخص النهائي",

  "status.queued": "في الانتظار",
  "status.running": "قيد التشغيل",
  "status.completed": "مكتمل",
  "status.partial": "مكتمل جزئياً",
  "status.failed": "فشل",
  "status.cancelled": "ملغى",
  "status.pending": "بانتظار الموافقة",
  "status.applied": "مُطبّق",
  "status.rejected": "مرفوض",

  "test.title": "الاختبار والتحقق",
  "test.subtitle":
    "أرسل رسالة سريعة لأي حساب محدد أو تجمع حسابات كامل للتحقق من الردود وزمن الاستجابة والتحويل التلقائي.",
  "blueprint.title": "مخطط الشركة",
  "connections.title": "الاتصالات",

  "studio.title": "استوديو الشركة",
  "studio.subtitle": "أنشئ وعدّل وانسخ وأدر الموظفين الافتراضيين والمهارات الهندسية القابلة لإعادة الاستخدام.",
  "studio.tab_employees": "الموظفون",
  "studio.tab_skills": "المهارات",
  "studio.new_employee": "+ موظف جديد",
  "studio.new_skill": "+ مهارة جديدة",
  "studio.edit": "تعديل",
  "studio.duplicate": "نسخ",
  "studio.delete": "حذف",
  "studio.protected_planner": "المخطط الأساسي (planner) مطلوب للمنسق التلقائي ولا يمكن حذفه.",
  "studio.builtin": "أساسي",
  "studio.custom": "مخصص",
  "studio.assigned_pool": "التجمع المسند",
  "studio.model_override": "تحديد النموذج",
  "studio.max_steps": "أقصى عدد خطوات",
  "studio.save_binding": "حفظ الربط",
  "studio.saving": "جارٍ الحفظ…",
  "studio.saved": "تم الحفظ ✓",
  "studio.view_prompt": "عرض التعليمات",
  "studio.hide_prompt": "إخفاء التعليمات",
  "studio.view_checklist": "عرض القائمة",
  "studio.hide_checklist": "إخفاء القائمة",
  "studio.modal_new_employee": "موظف افتراضي جديد",
  "studio.modal_edit_employee": "تعديل موظف افتراضي",
  "studio.modal_new_skill": "مهارة هندسية جديدة",
  "studio.modal_edit_skill": "تعديل مهارة هندسية",
  "studio.field_slug": "المعرّف البرمجي (أحرف صغيرة وأرقام و _ أو -)",
  "studio.field_name": "الاسم المعروض",
  "studio.field_role": "الدور / المسمى الوظيفي",
  "studio.field_department": "القسم",
  "studio.field_description": "وصف مختصر",
  "studio.field_instructions": "تعليمات النظام (System Prompt)",
  "studio.field_skills": "المهارات المرفقة",
  "studio.field_tags": "الوسوم (مفصولة بفواصل)",
  "studio.field_checklist": "إرشادات / قائمة Markdown",
  "studio.save": "حفظ",
  "studio.create": "إنشاء",
  "studio.cancel": "إلغاء",
  "studio.confirm_delete_agent": "هل تريد حذف الموظف '{name}' ({slug})؟",
  "studio.confirm_delete_skill": "هل تريد حذف المهارة '{name}' ({slug})؟",

  "analytics.title": "الإحصائيات وتوزيع الحمل",
  "analytics.subtitle": "قياسات توجيه مباشرة من SmartPoolRouter عبر الحسابات والتجمعات والموظفين.",
  "analytics.window_24h": "24 ساعة",
  "analytics.window_7d": "7 أيام",
  "analytics.window_all": "الكل",
  "analytics.reset_logs": "مسح السجل",
  "analytics.confirm_reset": "هل تريد مسح جميع سجلات قياسات التوجيه؟ لن تتأثر الحسابات أو المهام.",
  "analytics.kpi_requests": "إجمالي الطلبات",
  "analytics.kpi_success_rate": "نسبة النجاح",
  "analytics.kpi_avg_latency": "متوسط الزمن",
  "analytics.kpi_failovers": "التحويلات / صحة الحسابات",
  "analytics.health_counts": "{a} نشط · {c} تبريد · {e} منتهي",
  "analytics.account_load": "توزيع الحمل عبر الحسابات",
  "analytics.pool_breakdown": "توزيع التجمعات",
  "analytics.agent_activity": "نشاط الموظفين",
  "analytics.recent_events": "أحدث أحداث التوجيه",
  "analytics.requests": "طلب",
  "analytics.failovers": "تحويلات",
  "analytics.col_time": "الوقت",
  "analytics.col_outcome": "النتيجة",
  "analytics.col_account": "الحساب",
  "analytics.col_pool": "التجمع",
  "analytics.col_agent": "الموظف",
  "analytics.col_latency": "الزمن",
  "analytics.col_detail": "التفاصيل",
  "analytics.empty_title": "لا توجد قياسات توجيه بعد",
  "analytics.empty_hint": "شغّل مهمة في المكتب الافتراضي أو أرسل رسالة في الاختبار والتحقق لمشاهدة توزيع الحمل.",

  "models.pool_default": "افتراضي التجمع",
  "models.sync_models": "مزامنة النماذج",
  "models.sync_all": "مزامنة الكل",
  "models.sync_now": "مزامنة الحسابات الآن",
  "models.syncing": "جارٍ المزامنة…",
  "models.synced_count": "{n} نموذج",
  "models.not_synced": "غير متزامن",
  "models.not_synced_yet": "غير متزامن بعد",
  "models.auto_plan": "تلقائي: {tier}",
  "models.effort": "مستوى التفكير",
  "models.effort_none": "بدون",
  "models.effort_minimal": "أدنى",
  "models.effort_low": "منخفض",
  "models.effort_medium": "متوسط",
  "models.effort_high": "مرتفع",
  "models.effort_xhigh": "فائق",
  "models.effort_max": "أقصى",
  "models.custom_id": "معرّف نموذج مخصص",
  "models.apply_custom": "تطبيق",
  "models.accounts_coverage": "{n}/{total} حساب",
  "models.empty_pool_notice":
    "لا توجد نماذج متزامنة لهذا التجمع بعد. شغّل المزامنة لاكتشاف النماذج الفعلية المتاحة لحساباتك.",
  "models.source_live_api": "مباشر",
  "models.source_cli_probe": "فحص CLI مباشر",
  "models.source_profile_cache": "ذاكرة الملف",
  "models.source_unverified": "غير متحقق",
};

const DICTS: Record<Language, Dictionary> = { en: EN, ar: AR };

interface I18nContextValue {
  lang: Language;
  setLang: (lang: Language) => void;
  isRtl: boolean;
  t: (key: string, params?: Record<string, string | number>) => string;
}

const I18nContext = createContext<I18nContextValue | null>(null);

function readInitialLanguage(): Language {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === "ar" || saved === "en") return saved;
  } catch {
    // ignore storage errors
  }
  return "en";
}

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Language>(readInitialLanguage);

  const setLang = useCallback((next: Language) => {
    setLangState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // ignore storage errors
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
  }, [lang]);

  const t = useCallback(
    (key: string, params?: Record<string, string | number>): string => {
      let text = DICTS[lang][key] ?? EN[key] ?? key;
      if (params) {
        for (const [k, v] of Object.entries(params)) {
          text = text.replace(`{${k}}`, String(v));
        }
      }
      return text;
    },
    [lang]
  );

  const value = useMemo(
    () => ({ lang, setLang, isRtl: lang === "ar", t }),
    [lang, setLang, t]
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (!ctx) {
    throw new Error("useI18n must be used inside LanguageProvider");
  }
  return ctx;
}
