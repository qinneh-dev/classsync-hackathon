/**
 * Bilingual strings for ClassSync.
 *
 * Arabic is a first-class language here, not a machine-translated afterthought:
 * university mail in Saudi Arabia arrives in both languages, often in the same
 * thread. Keys are stable identifiers; the backend also returns error *codes*
 * rather than sentences so they can be translated here too.
 */
const I18N = {
  en: {
    dir: 'ltr',
    locale: 'en-SA-u-ca-gregory',
    label: 'English',
    // Header
    tagline: 'Your inbox, on your calendar',
    syncNow: 'Sync now',
    syncing: 'Syncing…',
    autoOn: 'Auto-sync on',
    autoOff: 'Auto-sync off',
    connectGoogle: 'Connect Google',
    disconnect: 'Disconnect',
    skipToContent: 'Skip to main content',
    // Panels
    inbox: 'Inbox',
    inboxEmpty: 'Connect Google to see your email.',
    agentActivity: 'Agent activity',
    activityEmpty: 'Run a sync to watch the agent work.',
    decisions: 'Decisions',
    autoAdded: 'Added automatically',
    needsApproval: 'Needs your approval',
    noAuto: 'No deadlines added yet.',
    noSuggested: 'Nothing waiting on you.',
    calendar: 'Calendar',
    calendarEmpty: 'Connect Google to see your calendar.',
    // Actions
    approve: 'Add to calendar',
    reject: 'Dismiss',
    // Categories
    academic_deadline: 'Graded deadline',
    optional_event: 'Optional event',
    irrelevant: 'No action needed',
    // Agent trace
    toolCall: 'called',
    get_current_datetime: 'checked today’s date',
    check_calendar_conflicts: 'checked your calendar for clashes',
    lookup_academic_calendar: 'looked up university term dates',
    recall_user_preferences: 'recalled what you’ve dismissed before',
    thinking: 'Reading the email…',
    decided: 'Decision',
    confidence: 'Confidence',
    refused: 'Refused',
    conflictWarning: 'Clashes with something already on your calendar',
    // Status
    pollStarted: 'Checking your inbox…',
    pollComplete: 'Sync complete',
    processedCount: (n) => `${n} email${n === 1 ? '' : 's'} processed`,
    // Errors, keyed to backend codes
    gmail_not_connected: 'Google is not connected. Choose “Connect Google” to start.',
    calendar_not_connected: 'Google Calendar is not connected.',
    gmail_quota_exceeded: 'Gmail is rate-limiting us. Try again in a few minutes.',
    gmail_error: 'Gmail could not be reached.',
    client_secret_missing: 'Google credentials are missing on the server.',
    classification_failed: 'The agent could not classify that email.',
    poll_failed: 'The sync did not finish.',
    network_error: 'Cannot reach the ClassSync backend. Is it running?',
    generic_error: 'Something went wrong.',
    // Footer
    poweredBy: 'Amazon Bedrock AgentCore + Strands Agents',
    dataResidency: 'Your data stays in this region',
    // Dates
    prevMonth: 'Previous month',
    nextMonth: 'Next month',
    thisMonth: 'This month',
    moreEvents: (n) => `+${n} more`,
    noEventsThisMonth: 'Nothing scheduled this month.',
    today: 'Today',
    tomorrow: 'Tomorrow',
    overdue: 'Overdue',
    allDay: 'All day',
  },

  ar: {
    dir: 'rtl',
    locale: 'ar-SA-u-ca-gregory',
    label: 'العربية',
    // Header
    tagline: 'بريدك على تقويمك',
    syncNow: 'مزامنة الآن',
    syncing: 'جارٍ المزامنة…',
    autoOn: 'المزامنة التلقائية مُفعّلة',
    autoOff: 'المزامنة التلقائية متوقفة',
    connectGoogle: 'ربط حساب Google',
    disconnect: 'إلغاء الربط',
    skipToContent: 'الانتقال إلى المحتوى',
    // Panels
    inbox: 'البريد الوارد',
    inboxEmpty: 'اربط حساب Google لعرض بريدك.',
    agentActivity: 'نشاط الوكيل',
    activityEmpty: 'ابدأ المزامنة لمتابعة عمل الوكيل.',
    decisions: 'القرارات',
    autoAdded: 'أُضيفت تلقائياً',
    needsApproval: 'بحاجة إلى موافقتك',
    noAuto: 'لم تُضف أي مواعيد بعد.',
    noSuggested: 'لا يوجد ما ينتظر إجراءً منك.',
    calendar: 'التقويم',
    calendarEmpty: 'اربط حساب Google لعرض تقويمك.',
    // Actions
    approve: 'إضافة إلى التقويم',
    reject: 'تجاهل',
    // Categories
    academic_deadline: 'موعد تسليم مُقيَّم',
    optional_event: 'حدث اختياري',
    irrelevant: 'لا يتطلب إجراءً',
    // Agent trace
    toolCall: 'استخدم',
    get_current_datetime: 'تحقّق من تاريخ اليوم',
    check_calendar_conflicts: 'راجع تقويمك بحثاً عن تعارض',
    lookup_academic_calendar: 'راجع التقويم الأكاديمي للجامعة',
    recall_user_preferences: 'استرجع ما تجاهلته سابقاً',
    thinking: 'يقرأ الرسالة…',
    decided: 'القرار',
    confidence: 'درجة الثقة',
    refused: 'مرفوض',
    conflictWarning: 'يتعارض مع موعد مسجّل في تقويمك',
    // Status
    pollStarted: 'يتحقق من بريدك…',
    pollComplete: 'اكتملت المزامنة',
    processedCount: (n) => `تمت معالجة ${n} رسالة`,
    // Errors
    gmail_not_connected: 'حساب Google غير مربوط. اختر «ربط حساب Google» للبدء.',
    calendar_not_connected: 'تقويم Google غير مربوط.',
    gmail_quota_exceeded: 'تم تجاوز حد الطلبات في Gmail. حاول بعد دقائق.',
    gmail_error: 'تعذّر الوصول إلى Gmail.',
    client_secret_missing: 'بيانات اعتماد Google غير موجودة على الخادم.',
    classification_failed: 'لم يتمكن الوكيل من تصنيف الرسالة.',
    poll_failed: 'لم تكتمل المزامنة.',
    network_error: 'تعذّر الوصول إلى خدمة ClassSync. تأكد من تشغيلها.',
    generic_error: 'حدث خطأ ما.',
    // Footer
    poweredBy: 'Amazon Bedrock AgentCore + Strands Agents',
    dataResidency: 'تبقى بياناتك في هذه المنطقة',
    // Dates
    prevMonth: 'الشهر السابق',
    nextMonth: 'الشهر التالي',
    thisMonth: 'هذا الشهر',
    moreEvents: (n) => `+${n} أخرى`,
    noEventsThisMonth: 'لا يوجد شيء مجدول هذا الشهر.',
    today: 'اليوم',
    tomorrow: 'غداً',
    overdue: 'فات موعده',
    allDay: 'طوال اليوم',
  },
};
