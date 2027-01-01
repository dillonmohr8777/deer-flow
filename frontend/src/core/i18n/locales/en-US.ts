import type { Translations } from "./types";

export const enUS: Translations = {
  // Locale meta
  locale: {
    localName: "English",
  },

  extensions: {
    title: "Extensions",
    navigation: "Extensions",
    search: "Search extensions by name or purpose",
    loading: "Loading extensions…",
    pageLoading: "Loading extension…",
    unavailable: "Extensions unavailable.",
    retry: "Retry",
    reload: "Reload",
    reloadAll: "Reload extensions (refresh page)",
    all: "All extensions",
    notInstalled: "This extension isn't installed.",
    enabledManaged: "Enabled · Managed by your administrator",
    disabledManaged: "Disabled · Managed by your administrator",
    deploymentHint:
      "Interface and browser features update on manual reload. Installation, activation and configuration are managed through deployment configuration or the CLI.",
    moduleUnavailable: "Page module unavailable",
    noResults: "No matching installed extensions.",
    pageUnavailable: "Extension page unavailable",
    pageUnavailableHint:
      "This page isn't registered, or its plugin is disabled or unavailable.",
    viewAll: "View extensions",
    viewFailed: "Plugin view unavailable. Reload to retry.",
    actionFailed: "Extension action unavailable. Try again.",
    view: (name) => `View ${name}`,
    open: (name) => `Open ${name}`,
  },

  capabilities: {
    toolsAndIntegrations: "Tools & integrations",
    icon: {
      title: "Plugin icon",
      upload: "Upload plugin icon",
      change: "Choose image",
      reset: "Restore default",
      hint: "PNG, JPG or WebP · up to 2 MB. Changes take effect when you save.",
      singleServer: "Upload an icon when adding one plugin at a time.",
      errors: {
        type: "Choose a PNG, JPG or WebP image.",
        size: "The image must be 2 MB or smaller.",
        invalid:
          "Can't read this image. Choose a valid image up to 16 megapixels.",
      },
    },
    directory: {
      categories: {
        office: "Office & collaboration",
        knowledge: "Documents & knowledge",
        research: "Search & research",
        business: "Business & data",
        development: "Development & operations",
        custom: "Custom plugins",
      },
      hints: {
        office: "Keep your team in sync",
        knowledge: "Make company knowledge accessible",
        research: "Find sources and turn them into insights",
        business: "Bring business context to every decision",
        development: "Connect the tools your team builds with",
        custom: "Your configured MCP servers",
      },
      connected: "Connected",
      native: "Built-in support",
      guide: "Setup guide",
      candidate: "Suggested",
      view: "View",
      allCategories: "All categories",
      source: "Open setup documentation",
      setup: "How to connect",
      notice:
        "Discover integrations for your team. Connect accounts and configure access when you need them.",
      configured: "Configured",
      nativeHint: "Supported by MomoBot · requires deployment configuration",
      guideHint: "Setup reference · not connected",
      unknownStatus: "Status unavailable",
      notConnected: "Not connected",
    },
    integrationSkills: "From plugins",
    sharedSkills: "Shared skills",
    title: "Capability Center",
    description: "Add tools and skills that help MomoBot work your way.",
    plugins: "Plugins",
    skills: "Skills",
    searchPlugins: "Search plugins by name or purpose",
    searchSkills: "Search skills by name or purpose",
    allPlugins: "All plugins",
    installed: "Installed",
    enabled: "Enabled",
    disabled: "Disabled",
    configure: "Configure",
    details: "View details",
    addPlugin: "Add MCP plugin",
    builtin: "Built-in",
    community: "Community",
    custom: "My skills",
    allSkills: "All skills",
    availablePlugins: "Available plugins",
    availableSkills: "Available skills",
    pluginHint:
      "Connect your everyday apps so your agent can access information and get work done.",
    skillHint:
      "Turn useful methods into skills, ready to use in any conversation.",
    noResults: "No matches found",
    noResultsHint: "Try a shorter search, or choose All categories.",
    skillsLoadFailed: "Couldn't load skills.",
    larkName: "Lark / Feishu",
    larkDescription:
      "Work with documents, messages, calendars, and multidimensional tables in your conversations.",
    larkTag: "Collaboration",
    connect: "Connect",
    notInstalled: "Not installed",
    mcpDescription: "Let your agent use the tools provided by this plugin.",
    mcpLabel: "MCP plugin",
    pluginSettings: "Plugin settings",
    communityTitle: "Bring a skill from the community",
    communityDescription:
      "Import a .skill file to manage and use it under My skills.",
    skillEnabled: "Enable skill",
    manage: "Manage",
  },

  // Common
  common: {
    home: "Home",
    tryAgain: "Try again",
    settings: "Settings",
    delete: "Delete",
    edit: "Edit",
    rename: "Rename",
    renameFailed: "Failed to rename thread.",
    share: "Share",
    openInNewWindow: "Open in new window",
    close: "Close",
    more: "More",
    search: "Search",
    loadMore: "Load more",
    showingOf: (loaded, total) => `Showing ${loaded} of ${total}`,
    download: "Download",
    thinking: "Thinking",
    artifacts: "Artifacts",
    public: "Public",
    custom: "Custom",
    notAvailableInDemoMode: "Not available in demo mode",
    pageNotAvailableTitle: "This page isn't available",
    pageNotAvailableDescription:
      "It isn't part of your account. You can pick up your chat with MomoBot any time.",
    backToChat: "Back to chat",
    loading: "Loading...",
    error: "Error:",
    version: "Version",
    lastUpdated: "Last updated",
    code: "Code",
    preview: "Preview",
    cancel: "Cancel",
    save: "Save",
    install: "Install",
    create: "Create",
    import: "Import",
    export: "Export",
    exportAsMarkdown: "Export as Markdown",
    exportAsJSON: "Export as JSON",
    exportSuccess: "Conversation exported",
    exportFailed: "Failed to export conversation.",
    regenerate: "Regenerate",
    editAndRerun: "Edit and rerun",
    updateAndRerun: "Update and rerun",
    editRerunWarning:
      "Rerunning restores conversation state only. Files, memory, and external actions aren't undone.",
    branch: "Branch conversation",
    showArtifacts: "Show artifacts of this conversation",
    browser: "Browser",
    showBrowser: "Open browser panel",
  },

  runDuration: {
    reasoning: "Reasoning",
    thinkingDeeply: "Thinking deeply",
    thoughtFor: (duration) => `Thought for ${duration}`,
    working: "Working…",
    completedIn: (duration) => `Completed in ${duration}`,
    description:
      "Total task time, including model reasoning, tool calls, and waiting.",
    lessThanSecond: "<1s",
    hours: (value) => `${value}h`,
    minutes: (value) => `${value}m`,
    seconds: (value) => `${value}s`,
    separator: " ",
  },

  // Home
  home: {
    docs: "Docs",
    blog: "Blog",
  },

  // Welcome
  welcome: {
    greeting: "What should the team take on?",
    createYourOwnSkill: "Create Your Own Skill",
    createYourOwnSkillDescription:
      "Create your own skill to release the power of MomoBot. With customized skills,\nMomoBot can help you search on the web, analyze data, and generate\n artifacts like slides, web pages and do almost anything.",
  },

  // Clipboard
  clipboard: {
    copyToClipboard: "Copy to clipboard",
    copiedToClipboard: "Copied to clipboard",
    failedToCopyToClipboard: "Failed to copy to clipboard",
    linkCopied: "Link copied to clipboard",
  },

  artifactEditing: {
    unsaved: "Unsaved",
    saving: "Saving...",
    saved: "Artifact saved",
    exit: "Exit editing",
    discard: "Discard changes",
    discardChanges: "Discard the unsaved changes to this artifact?",
    conflict:
      "This artifact changed after you started editing. Discard your draft and reload before saving.",
    conflictShort: "Changed remotely",
    runInProgress: "Wait for the current agent run to finish before saving.",
    saveFailed: "Failed to save artifact",
  },

  artifactPreview: {
    limited: (previewSize, totalSize) =>
      totalSize
        ? `Showing the first ${previewSize} of ${totalSize}.`
        : `Showing the first ${previewSize}.`,
    loadFullFile: "Load full file",
    loadingFullFile: "Loading full file...",
    previewFailed:
      "This file couldn't be previewed. You can still download it.",
    viewSource: "View source",
    missingTarget: "This link doesn't say which artifact to display.",
  },

  artifactTable: {
    title: "Table preview",
    header: "First row as header",
    column: (index) => `Column ${index}`,
    total: (count) => `${count} rows`,
    sample: (count) => `Preview of first ${count} rows`,
    range: (start, end, limited) =>
      `${start} to ${end}${limited ? " of preview" : ""}`,
    columnsLimited: "Showing the first 50 columns of the preview.",
    uneven:
      "Some rows have different numbers of fields. Missing fields are marked.",
    empty: "This file is empty.",
    incomplete:
      "No complete records fit in this preview. View the source or download the file.",
    failed:
      "Unable to preview this table reliably. View the source or download the file.",
    retry: "Retry preview",
    previous: "Previous page",
    next: "Next page",
    cell: (row, column) => `View cell: row ${row}, column ${column}`,
    cellValue: "Cell value",
    missing: "Missing",
    savedVersion:
      "Opens or downloads the saved file. Your draft hasn't been saved.",
  },

  artifactArchive: {
    downloadCurrent: (count) =>
      `Download current versions (${count} ${count === 1 ? "file" : "files"})`,
    currentVersionNotice:
      "The file list comes from this response. Contents are the current versions and may have changed.",
    downloadFailed: "Failed to download artifact archive.",
  },

  modelPicker: {
    title: "Choose a model",
    favorites: "Favorites",
    otherModels: "Other models",
    noModels: "No models available",
    favoriteModel: (label) => `Favorite ${label}`,
    repeatedName: (position, total) => `${position} of ${total}`,
    sessionOnly: "Favorites are stored for this session only.",
  },

  // Citations
  citations: {
    viewKnowledgeSource: (title: string) => `View source: ${title}`,
    sourcePages: (pages: string) => `Pages ${pages}`,
    retrievedExcerpt:
      "Evidence captured when this answer was researched. The source document may have changed since retrieval.",
    excerptTruncated: "This excerpt was shortened to fit the retrieval limit.",
    sourceUnavailable:
      "Source evidence is unavailable in the loaded conversation.",
    knowledgeSourcesSummary: (count: number) => `${count} knowledge sources`,
    sourcesSummary: (count) =>
      `Used ${count} ${count === 1 ? "source" : "sources"}`,
    citeCount: (count) => `${count} ${count === 1 ? "cite" : "cites"}`,
    copyReference: (title) => `Copy ${title} reference`,
    copiedReference: (title) => `Copied ${title} reference`,
  },

  // Workspace Changes
  workspaceChanges: {
    title: "Workspace changes",
    editedTitle: (count) => `Edited ${count} ${count === 1 ? "file" : "files"}`,
    badge: (count, additions, deletions) =>
      `${count} ${count === 1 ? "file" : "files"} changed +${additions} -${deletions}`,
    viewChanges: "View changes",
    created: "Created",
    modified: "Modified",
    deleted: "Deleted",
    openFile: "Open file",
    loading: "Loading workspace changes...",
    noChanges: "No workspace changes recorded.",
    diffUnavailable: "Diff unavailable",
    binaryUnavailable: "Binary file. Diff unavailable.",
    largeUnavailable: "Large file. Diff omitted.",
    sensitiveUnavailable: "Sensitive path. Content hidden.",
    truncatedUnavailable: "Diff omitted because the change set is too large.",
    symlinkUnavailable: "Symlink change. Diff unavailable.",
    truncatedSummary: "Some changes were truncated.",
  },

  // Input Box
  inputBox: {
    placeholder: "How can I assist you today?",
    disclaimer: "Agents can make mistakes. Check the record.",
    createSkillPrompt:
      "We're going to build a new skill step by step with `skill-creator`. To start, what do you want this skill to do?",
    addAttachments: "Add attachments",
    referenceConversations: "Reference a conversation",
    referenceConversationsSearch: "Search conversations",
    referenceConversationsEmpty: "No conversations found",
    referenceConversationsLimit: (max: number) =>
      `Up to ${max} conversations per message`,
    referenceConversationsRemove: (title: string) =>
      `Remove reference to ${title}`,
    referencedConversations: "Referenced conversations",
    removeProjectAttachment: "Remove attached document",
    inputPolish: "Polish input",
    inputPolishing: "Polishing input...",
    inputPolishNoChanges: "This input is already clear.",
    inputPolishFailed: "Failed to polish input.",
    inputPolishUndo: "Undo polish",
    inputPolishCancel: "Cancel polishing",
    voiceInputStartLabel: "Dictate with voice",
    voiceInputStopLabel: "Stop voice input",
    voiceInputStart:
      "Dictate with voice. MomoBot receives only transcribed text; audio is handled by your browser or system speech service.",
    voiceInputStop: "Stop voice input",
    voiceInputListening: "Listening... Click to stop voice input.",
    voiceInputUnsupported:
      "Voice input isn't supported in this browser. Try Chrome or Edge.",
    voiceInputPermissionDenied:
      "Microphone access was denied. Allow microphone access and try again.",
    voiceInputMicrophoneUnavailable:
      "No microphone was detected. Check your device input and try again.",
    voiceInputUnsupportedLanguage:
      "Voice input doesn't support the current language in this browser.",
    voiceInputNetworkError:
      "Voice input couldn't reach the browser speech service.",
    voiceInputNoSpeech: "No speech was detected. Please try again.",
    voiceInputFailed: "Voice input failed. Please try again.",
    mode: "Mode",
    flashMode: "Flash",
    flashModeDescription: "Fast and efficient, but may not be accurate",
    reasoningMode: "Reasoning",
    reasoningModeDescription:
      "Reasoning before action, balance between time and accuracy",
    proMode: "Pro",
    proModeDescription:
      "Reasoning, planning and executing, get more accurate results, may take more time",
    ultraMode: "Ultra",
    ultraModeDescription:
      "Pro mode with subagents to divide work; best for complex multi-step tasks",
    reasoningEffort: "Reasoning effort",
    reasoningEffortMinimal: "Minimal",
    reasoningEffortMinimalDescription: "Retrieval + Direct Output",
    reasoningEffortLow: "Low",
    reasoningEffortLowDescription: "Simple Logic Check + Shallow Deduction",
    reasoningEffortMedium: "Medium",
    reasoningEffortMediumDescription:
      "Multi-layer Logic Analysis + Basic Verification",
    reasoningEffortHigh: "High",
    reasoningEffortHighDescription:
      "Full-dimensional Logic Deduction + Multi-path Verification + Backward Check",
    followupLoading: "Generating follow-up questions...",
    easyStarterHelp: "Help me with something, step by step",
    easyStarterExplain: "Explain this in plain words",
    easyStarterPlan: "What should I do next?",
    followupConfirmTitle: "Send suggestion?",
    followupConfirmDescription:
      "You already have text in the input. Choose how to send it.",
    followupConfirmAppend: "Append & send",
    followupConfirmReplace: "Replace & send",
    suggestionPlaceholderRequired:
      "Replace the suggestion placeholder before sending.",
    goalCommandDescription: "Set, show, or clear an active goal",
    compactCommandDescription:
      "Compact earlier context while keeping the full chat visible",
    goalLabel: "Goal",
    goalContinuing: "Continuing {count}/{max}",
    goalContinuationTooltip:
      "Auto-continued {count}/{max} times toward the goal; stops at the limit.",
    goalSet: "Goal set.",
    goalCleared: "Goal cleared.",
    goalNone: "No active goal.",
    goalActive: "Active goal: {goal}",
    goalFailed: "Goal command failed.",
    goalTooLong: "Goal is too long. Keep it under {max} characters.",
    goalLengthCounter: "Goal length: {length}/{max} characters",
    compactSuccess:
      "Earlier context compacted. The full chat remains visible; future model calls will use the summary and recent messages.",
    compactSkipped: "The current context doesn't need compaction yet.",
    compactFailed: "Context compaction failed.",
    startersLabel: "Start from",
    starters: [
      {
        label: "Plan a client delivery",
        prompt:
          "Plan this month's delivery for [client]: what we owe them, who owns each piece, and what's blocked. Ask me for anything you can't find.",
      },
      {
        label: "Research with sources",
        prompt:
          "Research [topic] and bring back sources I can check. Keep what's confirmed apart from what's still open.",
      },
      {
        label: "Draft a client report",
        prompt:
          "Draft this month's report for [client]: results, spend, and next steps. Mark every number you couldn't verify.",
      },
    ],
    pleaseWaitStreaming: "Please wait for the current response to finish.",
    stopStreamingUnavailable:
      "Stopping the running turn isn't permitted for your role.",
    startTurnUnavailable: "Starting a new turn isn't permitted for your role.",
    send: "Send",
    stopRun: "Stop the running turn",
  },

  // Sidebar
  sidebar: {
    newChat: "New chat",
    chats: "Chats",
    channels: "Channels",
    recentChats: "Recent chats",
    demoChats: "Demo chats",
    agents: "Agents",
    momobotAgents: "MomoBot Agents",
    aboutMomobot: "About MomoBot",
    scheduledTasks: "Scheduled tasks",
    agentsDisabledTooltip: "Feature not enabled",
  },

  // Knowledge scope for custom-agent chat
  knowledge: {
    scope: {
      title: "Knowledge scope",
      description:
        "Choose which allowed knowledge bases and documents this agent may search.",
      buttonAll: "Knowledge · All",
      buttonDisabled: "Knowledge · Off",
      buttonDatasets: (datasets) =>
        `Knowledge · ${datasets} ${datasets === 1 ? "base" : "bases"}`,
      buttonDatasetsAndDocuments: (datasets, documents) =>
        `Knowledge · ${datasets} ${datasets === 1 ? "base" : "bases"} · ${documents} ${documents === 1 ? "file" : "files"}`,
      allDatasets: "All allowed knowledge bases",
      selectedDatasets: "Selected knowledge bases",
      disabled: "Off",
      allDocuments: "All searchable files",
      selectedDocuments: "Selected files",
      searchDatasets: "Search knowledge bases",
      searchDocuments: "Search files",
      selectedCount: (count) => `${count} selected`,
      files: "Files",
      notSearchable: "Not searchable",
      loadFailed:
        "The catalog couldn't be loaded. Your current selection is unchanged.",
      selectionInvalid: "This selection exceeds the supported size limits.",
      previous: "Previous",
      next: "Next",
      agentUnavailable: "This agent doesn't allow the knowledge tool group.",
      apply: "Apply",
      historyAll: "Knowledge: all allowed bases",
      historyDisabled: "Knowledge: off",
      historySelected: (datasets, documents) =>
        documents > 0
          ? `Knowledge: ${datasets} ${datasets === 1 ? "base" : "bases"}, ${documents} ${documents === 1 ? "file" : "files"}`
          : `Knowledge: ${datasets} ${datasets === 1 ? "base" : "bases"}`,
    },
  },
  // Sidebar projects section
  projects: {
    title: "Projects",
    newProject: "New project",
    namePlaceholder: "Project name",
    moveToProject: "Move to project",
    moveToProjectHint:
      "Moving a chat doesn't remove the content already in it.",
    removeFromProject: "Remove from project",
    archive: "Archive",
    restore: "Restore",
    deleteProject: "Delete project",
    deleteProjectConfirm:
      "Deleting this project unlinks its chats; chats, their history, and their files aren't deleted. Shelf documents move to trash and stay recoverable for the retention window.",
    archived: "Archived",
    empty: "No chats in this project yet.",
    newChat: "New chat",
    create: "Create",
    createFailed: "Failed to create project",
    moveFailed: "Failed to move chat",
    archiveFailed: "Failed to archive project",
    restoreFailed: "Failed to restore project",
    deleteFailed: "Failed to delete project",
    switchToGrouped: "Group chats by project",
    switchToFlat: "Show flat chat list",
    threads: "Chats",
    threadsLoadFailed: "Couldn't load project chats",
    untitled: "Untitled",
    settings: "Settings",
    notFound: "Project not found or deleted.",
    projectUnavailable:
      "Couldn't link the chat to the project. Your message wasn't sent. Try again.",
    documents: "Documents",
    documentsEmptyTitle: "No documents yet",
    documentsEmptyHint:
      "Upload files or save conversation files to build this project's shelf.",
    instructions: "Instructions",
    instructionsPlaceholder:
      "Background, goals, and conventions the agent should always know for this project…",
    instructionsByteCount: (used, max) => `${used} / ${max} bytes`,
    instructionsTooLong: (max) =>
      `Instructions are over the ${max}-byte limit. Shorten them to save.`,
    instructionsSaved: "Saved",
    instructionsSaveFailed: "Failed to save instructions",
    documentsShelf: "Shelf",
    documentsShelfHint: "Drop files here to add them to the shelf",
    uploadDocuments: "Upload",
    uploadingDocuments: "Uploading…",
    uploadDocumentFailed: "Failed to upload document",
    documentFromThread: (threadName, kind) => `from ${threadName} · ${kind}`,
    documentKindUpload: "upload",
    documentKindOutput: "output",
    attachToThread: "Attach to chat",
    attachDialogTitle: "Attach to chat",
    attachDialogHint: "Choose a chat to attach this document to.",
    attachNoThreads: "No chats available.",
    attachFailed: "Failed to attach document",
    attachedToThread: (name) => `Attached "${name}"`,
    moveDocumentToTrash: "Move to trash",
    moveDocumentToTrashTitle: "Move to trash?",
    moveDocumentToTrashConfirm: (name, days) =>
      `"${name}" will move to the trash and stay recoverable for ${days} days.`,
    deleteDocumentFailed: "Failed to move document to trash",
    contentMissing: "Content missing",
    previewUnsupported:
      "This file type can't be previewed in the browser. Download it to view it.",
    archivedDocumentsBanner:
      "This project is archived. Documents are read-only: upload, save to project and trash are unavailable.",
    conversationFiles: "Conversation files",
    conversationFilesEmpty: "No files in this project's chats yet.",
    threadFilesTruncated: (count) =>
      `Only the first ${count} files of this chat are shown.`,
    threadFilesBrowseInThread: "Browse all files in the chat",
    saveToProject: "Save to project",
    saveToProjectFailed: "Failed to save file to project",
    savedToProject: (name) => `Saved "${name}" to the shelf`,
    shelfNameLabel: "Shelf name",
    viewTrash: "Trash",
    openTrash: "Open trash",
    trashNote: (days) =>
      `Removed documents wait in the trash for ${days} days before they're deleted.`,
    documentColumnName: "Document",
    documentColumnSource: "Source",
    documentColumnAdded: "Added",
    documentColumnSize: "Size",
    documentSourceSlack: "Slack channel",
    documentSourceUpload: "Uploaded",
    notFoundHint:
      "It may have been deleted, or it belongs to another workspace.",
    backToChats: "Back to chats",
    documentsLoadFailed: "Couldn't load project documents",
    threadFilesLoadFailed: "Couldn't load conversation files",
    interimMemoryNotice:
      "Memory stays global for now: anything discussed in a project may enter your global memory until per-project memory arrives in Phase 3.",
  },

  trash: {
    title: "Trash",
    empty: "Trash is empty.",
    emptyHint:
      "Anything you move to the trash from a project's Documents tab waits here.",
    loadFailed: "Couldn't load trash",
    retry: "Try again",
    originProject: (projectName) => `from ${projectName}`,
    unknownProject: "Unknown project",
    retentionLeft: (days) =>
      days <= 0
        ? "Less than a day left"
        : days === 1
          ? "1 day left"
          : `${days} days left`,
    retentionNote: (days) =>
      `Documents you remove from a project wait here for ${days} days, then they're deleted for good.`,
    restore: "Restore",
    restoreFailed: "Failed to restore document",
    restoredToast: (name) => `Restored "${name}"`,
    restoreMergedToast: (name) =>
      `"${name}" matched existing shelf content, so it was merged.`,
    restoreConflict:
      "This document's content is missing or damaged, so it stays in the trash.",
    restorePickProjectTitle: "Choose a project",
    restorePickProjectHint:
      "The original project is gone or archived. Pick an active project to restore into.",
    deletePermanently: "Delete permanently",
    deletePermanentlyTitle: "Delete permanently?",
    deletePermanentlyConfirm: (name) =>
      `"${name}" will be permanently deleted. This can't be undone.`,
    purgeFailed: "Failed to delete document",
    emptyTrash: "Empty trash",
    emptyTrashTitle: "Empty trash?",
    emptyTrashConfirm: (count) =>
      count === 1
        ? "1 document will be permanently deleted. This can't be undone."
        : `${count} documents will be permanently deleted. This can't be undone.`,
    emptyTrashFailed: "Failed to empty trash",
  },

  backgroundTasks: {
    label: "Background tasks",
    title: "Background tasks",
    description: "Long-running MCP work for this chat.",
    active: "Active",
    recent: "Recent",
    empty: "No background tasks yet",
    emptyHint: "Long-running MCP tasks started in this chat will appear here.",
    loadFailed: "Couldn't load background tasks",
    retry: "Try again",
    cancel: "Cancel task",
    cancelling: "Cancelling…",
    cancelFailed: "Failed to cancel task",
    cancellationRetrying: (attempt) =>
      `Cancellation attempt ${attempt} failed; MomoBot will keep retrying.`,
    notificationRetrying: (attempt) =>
      `Chat notification attempt ${attempt} failed; MomoBot will retry with backoff.`,
    notificationStopped:
      "Chat notification delivery stopped after repeated or permanent failures.",
    trackingDegraded: "Status checks are delayed; MomoBot is still retrying.",
    viewDetails: "View details",
    hideDetails: "Hide details",
    detailsFailed: "Couldn't load task details",
    result: "Result",
    resultArtifact: "Result artifact",
    inputRequired: "Input required",
    inputUnavailable:
      "This integration can't send your response back to the remote task yet.",
    lastPollError: "Latest status error",
    created: (time) => `Started ${time}`,
    updated: (time) => `Updated ${time}`,
    status: {
      submitted: "Submitted",
      working: "Working",
      inputRequired: "Input needed",
      completed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled",
    },
  },

  subagentBatches: {
    label: "Batches",
    title: "Subagent batches",
    description: "Durable, restart-safe work for many independent items.",
    workerUnavailable:
      "The batch worker isn't running. Historical batches remain available in read-only mode.",
    empty: "No subagent batches yet",
    emptyHint: "Explicit batch_task submissions in this chat will appear here.",
    loadFailed: "Couldn't load subagent batches",
    active: "Active",
    recent: "Recent",
    pause: "Pause",
    resume: "Resume",
    cancel: "Cancel",
    retryItem: "Retry",
    exportResults: "Export JSONL",
    viewItems: "View items",
    hideItems: "Hide items",
    itemsFailed: "Couldn't load batch items",
    progress: (completed, total) => `${completed} of ${total} terminal`,
    limits: (live, running) => `Live ${live} · running ${running}`,
    status: {
      queued: "Queued",
      running: "Running",
      paused: "Paused",
      completed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled",
    },
  },

  // Scheduled tasks
  scheduledTasks: {
    lede: "Prompts that run on a clock. Every run leaves a record below.",
    empty:
      "Nothing is scheduled yet. Pick a recipe above, or write a prompt and choose when it runs.",
    scheduleType: {
      cron: "Recurring",
      once: "One-time",
      interval: "Interval",
    },
    preset: {
      label: "Repeat",
      hourly: "Hourly",
      daily: "Daily",
      weekly: "Weekly",
      monthly: "Monthly",
      custom: "Custom cron",
    },
    fields: {
      minute: "Minute",
      time: "Time",
      weekday: "On",
      dayOfMonth: "Day of month",
      cron: "Cron expression",
      cronPlaceholder: "0 9 * * *",
      runAt: "Run at",
      invalidRunAt:
        "This local time doesn't exist in the selected timezone. Choose another time.",
      timezone: "Timezone",
      intervalAmount: "Every",
      intervalUnitSeconds: "seconds",
      intervalUnitMinutes: "minutes",
      intervalUnitHours: "hours",
      intervalMinHint: "Minimum 60 seconds (the default server floor).",
    },
    weekdays: {
      mon: "Mon",
      tue: "Tue",
      wed: "Wed",
      thu: "Thu",
      fri: "Fri",
      sat: "Sat",
      sun: "Sun",
    },
    preview: "Preview",
    cronHelp: "Open crontab.guru",
    create: {
      title: "Create scheduled task",
      newTask: "New scheduled task",
      taskTitle: "Task title",
      prompt: "Prompt",
      agent: "Agent",
      leadAgent: "Default agent",
      submit: "Create",
      fillRequired: "Fill all required fields",
    },
    context: {
      fresh: "Fresh thread",
      reuse: "Reuse thread",
      threadIdPlaceholder: "Thread ID",
      reuseNoticeTitle: "Uses this thread's conversation history",
      reuseNoticeDescription:
        "If this thread has an active run at the scheduled time, MomoBot queues this occurrence and starts it when the thread is available. It fails if the configured queue wait limit is exceeded.",
    },
    search: {
      placeholder: "Search task titles or prompts",
      clear: "Clear search",
      noResults: "No tasks match your search and filters.",
    },
    filters: {
      status: "Status",
      type: "Type",
      allStatuses: "All statuses",
      enabled: "Enabled",
      paused: "Paused",
      completed: "Completed",
      failed: "Failed",
      allTypes: "All types",
      cron: "Cron",
      once: "Once",
      interval: "Interval",
    },
    detail: {
      contextMode: "Context mode",
      agent: "Agent",
      thread: "Thread",
      lastThread: "Last thread",
      schedule: "Schedule",
      nextRun: "Next run",
      lastRun: "Last run",
      lastRunId: "Last run id",
      lastError: "Last error",
      runsCount: "{count} runs",
      runsCountOne: "{count} run",
      noRuns: "No runs yet",
      noSelection: "No scheduled task selected",
      filteredByThread: "Filtered by thread: {id}",
      loadFailed: "Failed to load scheduled tasks",
      notScheduled: "Not scheduled",
      never: "Never",
      none: "None",
    },
    actions: {
      edit: "Edit",
      cancelEdit: "Cancel edit",
      pause: "Pause",
      resume: "Resume",
      trigger: "Trigger now",
      duplicate: "Duplicate",
      duplicateTitleSuffix: " (Copy)",
      delete: "Delete",
    },
    deleteConfirm:
      "Are you sure you want to delete this scheduled task? This action can't be undone.",
    errors: {
      create: "Failed to create scheduled task",
      update: "Failed to update scheduled task",
      pause: "Failed to pause scheduled task",
      resume: "Failed to resume scheduled task",
      trigger: "Failed to trigger scheduled task",
      delete: "Failed to delete scheduled task",
    },
    edit: {
      titlePlaceholder: "Edit title",
      promptPlaceholder: "Edit prompt",
      submit: "Save edit",
    },
    status: {
      enabled: "Enabled",
      paused: "Paused",
      running: "Running",
      completed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled",
    },
    history: {
      navigation: "Run history pages",
      newer: "Newer runs",
      older: "Older runs",
      latest: "Latest runs",
      page: "Page {page}",
      paused:
        "Automatic refresh is paused on older pages. Return to latest for current runs.",
      loading: "Loading runs…",
      loadFailed: "Couldn't load run history.",
      retry: "Retry history",
    },
    runTrigger: { scheduled: "scheduled", manual: "manual" },
    runStatus: {
      queued: "Queued",
      launching: "Launching",
      running: "Running",
      success: "Success",
      failed: "Failed",
      skipped: "Skipped",
      interrupted: "Interrupted",
    },
    recipes: {
      label: "Quick create",
      morningBrief: {
        title: "Morning client brief",
        desc: "Weekday mornings: replies, approvals and stalled work, by client",
      },
      clientReport: {
        title: "Weekly client report draft",
        desc: "Friday afternoons: a cited report draft for one client, for review",
      },
      siteWatch: {
        title: "Daily website watch",
        desc: "Every morning: which client sites are down or changed",
      },
      visibility: {
        title: "Weekly SEO and AI-answer check",
        desc: "Wednesdays: search rank and AI-answer mentions, with fixes",
      },
      pipeline: {
        title: "Monday pipeline and follow-ups",
        desc: "Mondays: open deals, overdue leads and follow-up drafts",
      },
    },
  },

  // Agents
  agents: {
    title: "Agents",
    description:
      "Create and manage custom agents with specialized prompts and capabilities.",
    newAgent: "New agent",
    emptyTitle: "No custom agents yet",
    emptyDescription:
      "Create your first custom agent with a specialized system prompt.",
    featureDisabledTitle: "Agents feature isn't enabled",
    featureDisabledDescription:
      "This feature isn't enabled on this server. Please contact your administrator.",
    loadFailed: "Couldn't load agents.",
    chat: "Chat",
    delete: "Delete",
    deleteConfirm:
      "Are you sure you want to delete this agent? This action can't be undone.",
    deleteSuccess: "Agent deleted",
    newChat: "New chat",
    createPageTitle: "Design your Agent",
    createPageSubtitle:
      "Describe the agent you want, and we will shape it together in conversation.",
    nameStepTitle: "Name your new Agent",
    nameStepHint:
      "Letters, digits and hyphens only, stored lowercase (for example code-reviewer)",
    nameStepPlaceholder: "e.g. code-reviewer",
    nameStepContinue: "Continue",
    nameStepInvalidError: "Invalid name. Use only letters, digits and hyphens.",
    nameStepAlreadyExistsError: "An agent with this name already exists",
    nameStepNetworkError:
      "Network request failed. Check your network or backend connection.",
    nameStepCheckError: "Couldn't verify name availability. Please try again.",
    nameStepCheckErrorWithDetail: "Name check failed: {detail}",
    nameStepApiDisabledError:
      "Custom agent management isn't enabled on this server. Please contact your administrator.",
    nameStepBootstrapMessage:
      "The new custom agent name is {name}. Help me design its purpose, behavior, and SOUL.md before saving it.",
    save: "Save agent",
    saving: "Saving agent...",
    saveRequested:
      "Save requested. MomoBot is generating and saving an initial version now.",
    saveHint:
      "You can save this agent at any time from the top-right menu, even if this is only a first draft.",
    saveCommandMessage:
      "Please save this custom agent now based on everything we've discussed so far. Treat this as my explicit confirmation to save. If some details are still missing, make reasonable assumptions, generate a concise first SOUL.md in English, and call setup_agent immediately without asking me for more confirmation.",
    agentCreatedPendingRefresh:
      "The agent was created, but MomoBot couldn't load it yet. Please refresh this page in a moment.",
    more: "More actions",
    agentCreated: "Agent created!",
    startChatting: "Start chatting",
    backToGallery: "Back to Gallery",
    settings: "Agent settings",
    settingsTitle: "Agent settings",
    settingsDisplayName: "Display name",
    settingsDisplayNameTooLong:
      "Display name must be at most 100 Unicode code points.",
    settingsDisplayNameHint:
      "Supports Unicode. Leave blank to use the agent identifier",
    settingsDescription:
      "Choose a display name and model defaults for this agent. Model changes take effect on the next message.",
    settingsKnowledge: "Default knowledge",
    settingsKnowledgeHint:
      "New conversations use this knowledge scope. Individual messages can override it. Selecting all knowledge bases removes the binding.",
    settingsKnowledgeReset: "Use all knowledge bases",
    settingsModel: "Default model",
    settingsModelDefault: "Use global default",
    settingsTemperature: "Temperature",
    settingsTemperatureHint:
      "0 = deterministic, higher = more creative (0 to 2).",
    settingsMaxTokens: "Max output tokens",
    settingsMaxTokensPlaceholder: "Inherit from model",
    settingsThinking: "Thinking mode",
    settingsThinkingOn: "On",
    settingsThinkingOff: "Off",
    settingsReasoningEffort: "Reasoning effort",
    settingsInherit: "Inherit",
    settingsSaved: "Agent settings saved",
    settingsInvalidTemperature: "Temperature must be between 0 and 2",
    settingsInvalidMaxTokens:
      "Max output tokens must be a positive integer up to 200,000",
  },

  // Breadcrumb
  breadcrumb: {
    workspace: "Workspace",
    chats: "Chats",
  },

  // Workspace
  workspace: {
    officialWebsite: "DeerFlow's official website",
    githubTooltip: "DeerFlow on GitHub",
    settingsAndMore: "Settings and more",
    visitGithub: "DeerFlow on GitHub",
    reportIssue: "Report an issue",
    contactUs: "Contact us",
    about: "About DeerFlow",
    logout: "Log out",
    gatewayUnavailable: "Gateway is temporarily unavailable.",
    gatewayUnavailableRetrying: "Retrying in the background…",
    modelLoadFailed:
      "Models couldn't be loaded. Model selection and token usage may be unavailable.",
    modelLoadRetry: "Retry",
    modelLoadRetrying: "Retrying…",
    noPhiBanner: "Please don't share patient or health information here.",
    noPhiBannerDetail:
      "This workspace is for marketing work only, and file uploads are turned off.",
  },

  // Conversation
  conversation: {
    noMessages: "No messages yet",
    startConversation: "Start a conversation to see messages here",
    branchCreated: "Conversation branch created",
    branchFailed: "Failed to branch conversation.",
    streamReplayGap:
      "Some live updates expired. The conversation was restored from saved state.",
    outlineLabel: "Conversation outline",
    outlineAttachmentFallback: "Image or file message",
  },

  // Chats
  chats: {
    deleteChat: "Delete chat",
    deleteConfirm: (title) =>
      `Delete “${title}”? This will delete the conversation and its files. This action can't be undone.`,
    deleteFailed: "Failed to delete chat. Please try again.",
    noActiveChats: "No recent chats",
    noActiveChatsHint:
      "Conversations you start with the team show up here, newest first.",
    activeChats: "Recent chats",
    archivedChats: "Archived",
    archiveChat: "Archive chat",
    restoreChat: "Restore chat",
    archiveSuccess: "Chat archived",
    restoreSuccess: "Chat restored",
    archiveFailed: "Failed to update archived chat",
    archiveDescription:
      "Archiving keeps messages and files. Running and scheduled tasks continue.",
    undoArchive: "Undo",
    noArchivedChats: "No archived chats",
    noMatchingChats: "No matching chats in the loaded conversations",
    loadChatsFailed: "Failed to load conversations",
    retryLoadChats: "Retry",
    searchChats: "Search chats",
    branchLabel: (title, parentTitle) => `${title}, branch of ${parentTitle}`,
    loadMoreToSearch: "Load more to search older conversations",
    loadingMore: "Loading more...",
    loadOlderChats: "Load older chats",
    pinChat: "Pin chat",
    unpinChat: "Unpin chat",
    pinChatFailed: "Failed to update pinned chat",
  },

  // Sidecar
  sidecar: {
    title: "Side chat",
    open: "Open side chat",
    close: "Close side chat",
    delete: "Delete side chat",
    deleteConfirm:
      "Are you sure you want to delete this side chat? This action can't be undone. To simply hide it, use the side chat toggle in the header instead.",
    deleteSuccess: "Side chat deleted",
    deleteFailed: "Failed to delete side chat.",
    addToConversation: "Add to conversation",
    askInSideChat: "Ask in side chat",
    reference: "Reference",
    selectedTextFragment: "{count} selected text fragment",
    selectedTextFragments: "{count} selected text fragments",
    clearReferences: "Clear selected references",
    emptyTitle: "Ask a follow-up",
    emptyDescription: "Ask a follow-up grounded in the referenced text.",
    placeholder: "Ask a deeper follow-up...",
    send: "Send",
    sendFailed: "Failed to send side chat message.",
    noContext: "No context selected",
    continuing: "Continue in this side chat",
    selectionCrossesMessages:
      "Selection spans multiple messages. Select text within a single reply to quote it.",
  },

  // Channels
  channels: {
    title: "Channels",
    connect: "Connect",
    modify: "Modify",
    reconnect: "Reconnect",
    disconnect: "Disconnect",
    connected: "Connected",
    notConnected: "Not connected",
    pending: "Pending",
    revoked: "Disconnected",
    disabled: "Disabled",
    unconfigured: "Not configured",
    unavailable: "Channel connections are unavailable right now.",
    unavailableShort: "Unavailable",
    setupTitle: (name: string) => `Connect ${name}`,
    setupEditTitle: (name: string) => `Modify ${name}`,
    wechatQr: {
      restart: "Scan again",
      restartHint:
        "Left the bot screen in WeChat? Start again with a new QR code.",
      restartKeepCommand:
        "The command you already copied stays valid until it expires.",
      autoSave: "Your token will be saved automatically after confirmation.",
      verifyTitle: "Enter the code shown in WeChat",
      verifyDescription: "Enter the digits on your phone to finish connecting.",
      verifyLabel: "Pairing code",
      verifySubmit: "Continue connecting",
      verifying: "Verifying…",
      network: "WeChat is temporarily unreachable. Retrying automatically…",
      invalid_response:
        "WeChat returned an unexpected response. Refresh the QR code and try again.",
      verification_rejected:
        "The code didn't match. Check the digits on your phone and try again.",
      verification_blocked:
        "Too many incorrect attempts. Wait a moment, then refresh the QR code.",
      already_bound:
        "WeChat says this bot is already linked. Close this dialog and check its connection, or choose a different bot on your phone.",
      saved: "Token saved securely",
      savedDescription:
        "MomoBot has saved your token on the server and started the WeChat channel.",
      bindTitle: "One more step: link your account",
      bindDescription:
        "Send this command to the bot in WeChat to link it to your MomoBot account.",
      bindWaiting: "Waiting for your message in WeChat…",
      bindLoading: "Preparing your account connection…",
      bindFailed:
        "Your token is saved, but account binding couldn't start. Try again.",
      bindExpired:
        "This binding code has expired. Generate a new one; no need to scan again.",
      bindRetry: "Generate binding code",
      copyCommand: "Copy command",
      copied: "Copied",
      copyFailed: "Couldn't copy. Select and copy the command above.",
      connectedTitle: "WeChat is connected",
      connectedDescription: "You can now send a message to your bot in WeChat.",
      done: "Done",

      login: "Scan QR code",
      manual: "Use token",
      description: "Connect WeChat to your MomoBot workspace.",
      loading: "Generating QR code…",
      imageTitle: "WeChat login QR code",
      scan: "Scan this code with WeChat, then confirm on your phone.",
      scanned: "Code scanned. Confirm the login on your phone.",
      expired: "This QR code has expired. Generate a new one.",
      failed: "WeChat login failed or was cancelled. Try again.",
      confirmed: "WeChat login confirmed.",
      retry: "Refresh QR code",
      methodLabel: "Connection method",
      tokenTitle: "Connect with a bot token",
      tokenDescription:
        "Paste your existing WeChat iLink bot token to connect.",
      tokenPlaceholder: "Paste your bot token",
      tokenHint:
        "Don’t have a token? Choose Scan QR code to connect with your phone.",
      privacy: "Credentials are saved only on your server.",
      waiting: "Waiting for scan",
      scannedTitle: "Scan complete",
      expiredTitle: "QR code expired",
      failedTitle: "Unable to connect",
    },
    setupDescription:
      "Enter the values needed by this server process. They're not written to config.yaml.",
    saveAndConnect: "Save and connect",
    saveChanges: "Save changes",
    descriptions: {
      buzz: "Buzz channels and direct messages through your MomoBot agent.",
      telegram: "Telegram direct messages through your MomoBot bot.",
      slack: "Slack workspace messages and mentions.",
      discord: "Discord server messages through your MomoBot bot.",
      feishu: "Feishu and Lark messages through your MomoBot app.",
      dingtalk: "DingTalk Stream Push messages through your MomoBot bot.",
      wechat: "WeChat iLink messages through your MomoBot bot.",
      wecom: "WeCom messages through your MomoBot AI bot.",
    },
    connectedAs: (name: string) => `Connected as ${name}.`,
  },

  // Page titles (document title)
  pages: {
    appName: "MomoBot",
    chats: "Chats",
    newChat: "New chat",
    untitled: "Untitled",
  },

  // Tool calls
  toolCalls: {
    details: "Tool details",
    toolName: "Tool name",
    callId: "Call ID",
    input: "Input",
    result: "Result",
    error: "Error",
    noResult: "No result received",
    emptyResult: "Empty result",
    truncated:
      "Preview truncated; copying includes only the displayed preview.",
    moreSteps: (count: number) => `${count} more step${count === 1 ? "" : "s"}`,
    lessSteps: "Less steps",
    executeCommand: "Execute command",
    presentFiles: "Present files",
    needYourHelp: "Need your help",
    useTool: (toolName: string) => `Use "${toolName}" tool`,
    searchFor: (query: string) => `Search for "${query}"`,
    searchForRelatedInfo: "Search for related information",
    searchForRelatedImages: "Search for related images",
    searchForRelatedImagesFor: (query: string) =>
      `Search for related images for "${query}"`,
    searchOnWebFor: (query: string) => `Search on the web for "${query}"`,
    viewWebPage: "View web page",
    listFolder: "List folder",
    readFile: "Read file",
    writeFile: "Write file",
    clickToViewContent: "Click to view file content",
    writeTodos: "Update to-do list",
    skillInstallTooltip: "Install skill and make it available to MomoBot",
    browserNavigate: (url: string) => `Open ${url} in browser`,
    browserNavigateGeneric: "Open page in browser",
    browserClick: "Click element in browser",
    browserType: "Type into browser field",
    browserSnapshot: "Read page in browser",
    browserGetText: "Read page text in browser",
    browserBack: "Go back in browser",
    browserScreenshot: "Capture browser screenshot",
    browserClose: "Close browser",
  },

  humanInput: {
    answered: "Answered",
    pending: "Sending...",
    readOnly: "Read only",
    otherLabel: "Other answer",
    otherPlaceholder: "Type another answer...",
    submit: "Submit",
    emptyError: "Enter an answer before submitting.",
    requiredError: "Fill in all required fields before submitting.",
    requiredA11yLabel: "required",
    selectPlaceholder: "Select...",
    answeredValue: (value: string) => `Answered: ${value}`,
  },

  // Subtasks
  uploads: {
    uploading: "Uploading...",
    uploadingFiles: "Uploading files, please wait...",
    limitsHint: (maxFiles: number, maxFileSize: string, maxTotalSize: string) =>
      `Add attachments (up to ${maxFiles} files, ${maxFileSize} each, ${maxTotalSize} total). Most regular file types are supported; compress macOS .app bundles first.`,
    filesTooLarge: (files: string, maxFileSize: string) =>
      `Files exceeding the ${maxFileSize} per-file limit weren't added: ${files}.`,
    tooManyFiles: (count: number, maxFiles: number) =>
      `${count} file${count === 1 ? " was" : "s were"} not added. You can attach up to ${maxFiles} files at once.`,
    totalSizeTooLarge: (count: number, maxTotalSize: string) =>
      `${count} file${count === 1 ? " was" : "s were"} not added. Attachments can total up to ${maxTotalSize}.`,
  },

  subtasks: {
    subtask: "Subtask",
    executing: (count: number) =>
      `Executing ${count === 1 ? "" : count + " "}subtask${count === 1 ? "" : "s in parallel"}`,
    in_progress: "Running subtask",
    completed: "Subtask completed",
    failed: "Subtask failed",
  },

  // Token Usage
  tokenUsage: {
    title: "Token usage in this chat",
    label: "Tokens",
    input: "Input",
    output: "Output",
    total: "Total",
    view: "Display",
    figure: (count: string) => `${count} tokens`,
    headerUnavailable: "Tokens unavailable",
    unavailable:
      "Unavailable. No reply in this chat has reported its token usage yet. Counts appear once a model reply reports them.",
    unavailableShort: "No usage returned",
    collecting: "Collecting tokens",
    note: "Header totals use persisted thread usage, plus visible in-flight usage while a run is still streaming. Per-turn and debug usage come from currently visible messages only. Totals may differ from provider billing pages.",
    presets: {
      off: "Off",
      summary: "Summary",
      perTurn: "Per turn",
      debug: "Debug",
    },
    presetDescriptions: {
      off: "Hide token usage in the header and conversation.",
      summary: "Show only the current conversation total in the header.",
      perTurn:
        "Show the header total and one token summary per assistant turn.",
      debug: "Show the header total and step-level token debugging details.",
    },
    finalAnswer: "Final answer",
    stepTotal: "Step total",
    sharedAttribution: "Shared across multiple actions in this step",
    subagent: (description: string) => `Subagent: ${description}`,
    startTodo: (content: string) => `Start To-do: ${content}`,
    completeTodo: (content: string) => `Complete To-do: ${content}`,
    updateTodo: (content: string) => `Update To-do: ${content}`,
    removeTodo: (content: string) => `Remove To-do: ${content}`,
  },

  contextUsage: {
    label: "Context",
    title: "Context window",
    badgeAriaLabel: (percentage: string) =>
      `Context window ${percentage}% full`,
    headerFigure: (percentage: string) => `${percentage}% context`,
    measured: (count: string, max: string, percentage: string) =>
      `${count} of ${max} tokens (${percentage}%)`,
    explanation:
      "How much of the model's context window this chat fills on its next reply. It measures size, not spend.",
    unavailable: "Unavailable. No context size is known for this model yet.",
  },

  // Shortcuts
  shortcuts: {
    searchActions: "Search actions...",
    noResults: "No results found.",
    actions: "Actions",
    keyboardShortcuts: "Keyboard Shortcuts",
    keyboardShortcutsDescription:
      "Navigate MomoBot faster with keyboard shortcuts.",
    openCommandPalette: "Open Command Palette",
    toggleSidebar: "Toggle Sidebar",
  },

  // Settings
  settings: {
    title: "Settings",
    description: "Adjust how MomoBot looks and behaves for you.",
    models: {
      title: "Models",
      description:
        "Manage shared models available to users. Models from the server configuration are read-only.",
      adminOnly:
        "Only administrators can manage shared models. This feature is unavailable in demos.",
      add: "Add model",
      loading: "Loading models…",
      failed: "Couldn't complete the request.",
      reload: "Reload",
      empty: "No models configured.",
      yaml: "Server configuration · read-only",
      enabled: "Enabled",
      disabled: "Disabled",
      conflict: "This name is reserved by the server configuration.",
      edit: "Edit model",
      enable: "Enable",
      disable: "Disable",
      formDescription:
        "Connect an OpenAI-compatible endpoint. Testing sends a short streaming tool-call request and may incur provider charges.",
      provider: "Provider",
      name: "Unique name",
      displayName: "Display name",
      endpoint: "Base URL",
      modelId: "Model ID",
      keepKey: "Leave blank to keep the saved key",
      optionalKey: "Optional for endpoints without authentication",
      clearKey: "Remove the saved API key",
      contextWindow: "Context window (optional)",
      maxTokens: "Maximum output tokens (optional)",
      vision: "Supports image input",
      cancel: "Cancel",
      test: "Test connection",
      working: "Working…",
      save: "Save",
      saved: "Model saved",
      success: "Streaming and tool-call test passed.",
      tool_call_missing:
        "The endpoint responded, but didn't return a tool call. Check the model’s tool support.",
      connection_failed:
        "Connection test failed. Check the endpoint, credentials, model ID and streaming/tool support.",
    },
    sections: {
      models: "Models",
      account: "Account",
      security: "Security",
      appearance: "Appearance",
      channels: "Channels",
      autonomy: "Autonomy & Tiers",
      memory: "Memory",
      subagents: "Subagents",
      notification: "Notification",
      experience: "Experience",
      audit: "Audit",
      invite: "Invite teammate",
      connectAi: "Connect your AI",
      about: "About",
    },
    connectAi: {
      title: "Connect your AI",
      description:
        "Plug Claude, ChatGPT or another MCP-capable assistant into Momo so you can ask about your clients without opening the app. It reads your assigned clients and stored reports. It never sends, posts or edits anything.",
      warningTitle: "Before you start",
      warnings: {
        password:
          "Treat the token like a password. Anyone who has it can read your client list and reports.",
        readOnly:
          "The token is read-only. It can look things up, but it cannot send, post, change or approve anything.",
        revoke:
          "If the token was shared, pasted in a chat or you are unsure who has it, revoke it below and make a new one.",
        dataLeaves:
          "What the assistant reads is sent to the AI company behind it. Only connect an assistant your agency allows for client data.",
      },
      createTitle: "Create a token",
      nameLabel: "Token name",
      namePlaceholder: "My Claude on my laptop",
      expiryLabel: "Expires after",
      expiryOption: (days) => `${days} days`,
      submit: "Create token",
      submitting: "Creating…",
      secretTitle: (name) => `Token "${name}" is ready`,
      secretLabel: "Your token",
      copySecret: "Copy token",
      copied: "Copied",
      copyFailed: "Couldn't copy. Select the token and copy it by hand.",
      secretShownOnce:
        "Shown once. This token can't be shown again, so copy it now and keep it somewhere safe.",
      secretDone: "I've copied it, hide it",
      listTitle: "Your tokens",
      listEmpty: "You have no active tokens.",
      listLoading: "Loading your tokens…",
      listFailed: "Couldn't load your tokens.",
      retry: "Try again",
      createdOn: (when) => `Created ${when}`,
      lastUsed: (when) => `Last used ${when}`,
      neverUsed: "Never used",
      expiresOn: (when) => `Expires ${when}`,
      noExpiry: "Does not expire",
      revoke: "Revoke",
      revokeConfirm: (name) =>
        `Revoke "${name}"? Any assistant using it stops working right away. This can't be undone.`,
      revokeConfirmYes: "Yes, revoke",
      revokeCancel: "Keep it",
      revoking: "Revoking…",
      setupTitle: "Set up your assistant",
      setupIntro: (url) =>
        `Momo's address for assistants is ${url}. Replace the placeholder token in each example with your own.`,
      snippetDesktopTitle: "Claude Desktop and similar apps",
      snippetDesktopNote:
        "For apps that read an mcpServers config file and let you set a header. Add this entry, then restart the app.",
      snippetGenericTitle: "Any other MCP client",
      snippetGenericNote:
        "Enter these three values wherever your client asks for a remote server.",
      snippetCurlTitle: "Test it with curl",
      snippetCurlNote:
        "Run this in a terminal. A list of Momo's tools means the token works. A 401 means the token is wrong, revoked or expired.",
      oauthNote:
        "Some assistants (including some Claude and ChatGPT connector screens) only accept OAuth sign-in or no sign-in, and have no place to enter a token. Momo uses a token, not OAuth, so those screens can't connect yet. Use an app that lets you set a header.",
      untestedNote:
        "These examples have not been tested against every assistant. Check your assistant's own instructions for where the server settings live.",
      copySnippet: "Copy",
      errors: {
        forbidden:
          "You don't have permission to manage tokens. Sign in again or ask an admin.",
        invalid: "Check the name and expiry, then try again.",
        unavailable: "Tokens are unavailable right now. Try again in a minute.",
        network:
          "Couldn't reach the server. Check your connection and try again.",
        unknown: "Something went wrong. Try again.",
      },
    },
    audit: {
      title: "Audit log",
      description:
        "Security and admin actions across the deployment. Read only.",
      adminOnly: "Only administrators can view the audit log.",
      loading: "Loading audit events…",
      failed: "Couldn't load audit events.",
      empty: "No audit events yet.",
      loadMore: "Load more",
      filterActionPrefix: "Action prefix",
      filterActor: "Actor",
      filterSince: "Since",
      filterUntil: "Until",
      apply: "Apply",
      clear: "Clear",
      columnTime: "Time",
      columnAction: "Action",
      columnActor: "Actor",
      columnTarget: "Target",
      columnOutcome: "Outcome",
      columnIp: "IP",
    },
    invite: {
      title: "Invite teammate",
      description:
        "Create a one-time sign-up link for a person to join a shared workspace. Owners and admins only.",
      notAllowed:
        "Only an owner or admin of a shared workspace can invite teammates.",
      loading: "Loading workspaces…",
      loadFailed: "Couldn't load your workspaces.",
      retry: "Try again",
      emailLabel: "Email",
      emailPlaceholder: "name@company.com",
      roleLabel: "Role",
      roleMember: "Member",
      roleAdmin: "Admin",
      roleClient: "Client",
      roleHelp: {
        member: "Member: uses the workspace, cannot manage people or settings.",
        admin: "Admin: can also manage members and workspace settings.",
        client:
          "Client: same access as a member, but never sees staff-only pages.",
      },
      workspaceLabel: "Workspace",
      submit: "Create invite link",
      submitting: "Creating…",
      successTitle: (email) => `Invite ready for ${email}`,
      linkLabel: "Invite link",
      copy: "Copy link",
      copied: "Copied",
      copyFailed: "Couldn't copy. Select the link and copy it by hand.",
      shownOnce:
        "Shown once. This link can't be shown again, so copy it now and send it to the invitee yourself.",
      expires: (when) => `Expires ${when}.`,
      inviteAnother: "Invite another person",
      errors: {
        frozen:
          "Invitations are paused while workspace isolation is upgraded. Existing members keep their access. Try again later.",
        forbidden:
          "You need to be an owner or admin of this workspace to invite people.",
        conflict:
          "That person has already been invited or is already a member.",
        invalidEmail: "Enter a valid email address.",
        invalid: "Check the email, role and workspace, then try again.",
        unavailable:
          "Invitations are unavailable right now. Try again in a minute.",
        network:
          "Couldn't reach the server. Check your connection and try again.",
        unknown: "Something went wrong creating the invite. Try again.",
      },
    },
    memory: {
      title: "Memory",
      description:
        "MomoBot automatically learns from your conversations in the background. These memories help MomoBot understand you better and deliver a more personalized experience.",
      empty: "No memory data to display.",
      rawJson: "Raw JSON",
      exportButton: "Export memory",
      exportSuccess: "Memory exported",
      importButton: "Import memory",
      importConfirmTitle: "Import memory?",
      importConfirmDescription:
        "This will overwrite your current memory with the selected JSON backup.",
      importFileLabel: "Selected file",
      importInvalidFile:
        "Failed to read the selected memory file. Please choose a valid JSON export.",
      importSuccess: "Memory imported",
      manualFactSource: "Manual",
      addFact: "Add fact",
      addFactTitle: "Add memory fact",
      editFactTitle: "Edit memory fact",
      addFactSuccess: "Fact created",
      editFactSuccess: "Fact updated",
      clearAll: "Clear all memory",
      clearAllConfirmTitle: "Clear all memory?",
      clearAllConfirmDescription:
        "This will remove all saved summaries and facts. This action can't be undone.",
      clearAllSuccess: "All memory cleared",
      factDeleteConfirmTitle: "Delete this fact?",
      factDeleteConfirmDescription:
        "This fact will be removed from memory immediately. This action can't be undone.",
      factDeleteSuccess: "Fact deleted",
      factContentLabel: "Content",
      factCategoryLabel: "Category",
      factConfidenceLabel: "Confidence",
      factContentPlaceholder: "Describe the memory fact you want to save",
      factCategoryPlaceholder: "context",
      factConfidenceHint: "Use a number between 0 and 1.",
      factSave: "Save fact",
      factValidationContent: "Fact content can't be empty.",
      factValidationConfidence: "Confidence must be a number between 0 and 1.",
      noFacts: "No saved facts yet.",
      summaryReadOnly:
        "Summary sections are read-only for now. You can currently add, edit, or delete individual facts, or clear all memory.",
      memoryFullyEmpty: "No memory saved yet.",
      factPreviewLabel: "Fact to delete",
      searchPlaceholder: "Search memory",
      filterAll: "All",
      filterFacts: "Facts",
      filterSummaries: "Summaries",
      noMatches: "No matching memory found.",
      markdown: {
        overview: "Overview",
        userContext: "User context",
        work: "Work",
        personal: "Personal",
        topOfMind: "Top of mind",
        historyBackground: "History",
        recentMonths: "Recent months",
        earlierContext: "Earlier context",
        longTermBackground: "Long-term background",
        updatedAt: "Updated at",
        facts: "Facts",
        empty: "(empty)",
        table: {
          category: "Category",
          confidence: "Confidence",
          confidenceLevel: {
            veryHigh: "Very high",
            high: "High",
            normal: "Normal",
            unknown: "Unknown",
          },
          content: "Content",
          source: "Source",
          createdAt: "CreatedAt",
          view: "View",
        },
      },
    },
    appearance: {
      themeTitle: "Theme",
      themeDescription:
        "Choose how the interface follows your device or stays fixed.",
      system: "System",
      light: "Light",
      dark: "Dark",
      systemDescription: "Match the operating system preference automatically.",
      lightDescription: "Bright palette with higher contrast for daytime.",
      darkDescription: "Dim palette that reduces glare for focus.",
      languageTitle: "Language",
      languageDescription: "Switch between languages.",
    },
    tools: {
      adminRequired: "Admin privileges are required to manage MCP tools.",
      empty: "No MCP tools configured.",
      addServer: "Add server",
      addServerDescription:
        "Paste the JSON definition published by the MCP server. Both a bare server map and one wrapped in `mcpServers` are accepted. Existing names must be changed through Edit.",
      addServerPlaceholder: `{
  "mcpServers": {
    "my-server": {
      "command": "npx",
      "args": ["-y", "@my-org/my-mcp-server"]
    }
  }
}`,
      serverDefinitionLabel: "MCP server JSON definition",
      definitionEmpty: "Paste an MCP server definition.",
      definitionInvalidJson: "Enter valid JSON.",
      definitionRootNotObject:
        "Enter a JSON object describing one or more MCP servers.",
      definitionNoServers: "No MCP server was found in the definition.",
      definitionServerNotObject:
        'The configuration for server "{name}" must be a JSON object.',
      editServer: "Edit MCP server",
      editServerDescription:
        'Edit the complete JSON definition for "{name}". The server name is fixed; add a new server and remove this one to rename it.',
      editSingleServer: "Edit exactly one MCP server at a time.",
      editServerNameMismatch:
        'Keep the existing server name "{name}" while editing.',
      serverAlreadyExists:
        'MCP server "{name}" already exists. Use Edit instead.',
      removeServer: "Remove MCP server",
      removeServerDescription:
        'Remove "{name}" from the MCP configuration? Its tools stop being available to agents.',
      unnamedServer: "(empty name)",
    },
    subagents: {
      title: "Subagents",
      description:
        "Reusable workers that the Lead Agent and permitted Custom Agents can delegate bounded tasks to.",
      executionNote:
        "Each invocation starts a fresh temporary context with no persistent chat or memory and can't ask the user follow-up questions. A system prompt changes behavior; tools and skills grant actual capabilities.",
      adminNote:
        "You can view the catalog. Only administrators can add, edit, enable, or delete subagents.",
      create: "Add subagent",
      empty: "No subagents are available.",
      sourceBuiltin: "Built-in",
      sourceConfig: "config.yaml",
      sourceManaged: "Managed",
      conflict: "Name conflict: excluded from runtime",
      overridden: "Some runtime values are overridden by config.yaml",
      createTitle: "Add managed subagent",
      editTitle: "Edit managed subagent",
      name: "Name",
      nameHint: "Use letters, numbers, and hyphens only.",
      displayName: "Display name",
      descriptionLabel: "Delegation description",
      systemPrompt: "System prompt",
      model: "Model",
      inheritModel: "Inherit from caller",
      tools: "Allowed tools (comma-separated)",
      skills: "Skills (comma-separated)",
      listModeAll: "Inherit all available",
      listModeNone: "Allow none",
      listModeSelected: "Allow selected names",
      listNamesPlaceholder: "Comma-separated names",
      maxTurns: "Maximum turns",
      timeout: "Timeout (seconds)",
      created: "Subagent created",
      saved: "Subagent saved",
      deleted: "Subagent deleted",
      deleteConfirm:
        "Delete this managed subagent? Custom Agents may keep referencing its name, and recreating the same name will reconnect those bindings. This can't be undone.",
      bindingTitle: "Subagent access",
      bindingDescription:
        "Choose which subagents this Custom Agent may invoke. This is enforced by the server.",
      allAllowed: "All enabled subagents",
      noneAllowed: "No subagents",
      selectedAllowed: "Selected subagents",
      missing: "Missing or unavailable; deselect to remove",
    },
    channels: {
      title: "Channels",
      description:
        "Connect IM accounts that can send messages to MomoBot from outside the browser.",
      disabled:
        "Channel connections aren't enabled on this server. Ask an administrator to enable channel_connections.",
    },
    integrations: {
      title: "Integrations",
      description:
        "Connect third-party tools and work platforms so agents can use them directly.",
      refresh: "Refresh",
      install: "Install",
      reinstall: "Reinstall",
      installing: "Installing...",
      ready: "Ready",
      pending: "Pending",
      available: "Available",
      unavailable: "Unavailable",
      connected: "Connected",
      loadFailed: "Failed to load integration status",
      adminRequired: "Admin privileges are required to install integrations.",
      lark: {
        title: "Lark / Feishu CLI",
        description:
          "Install the official Lark/Feishu agent skills and let agents use Lark after authorization.",
        skillPack: "Skill pack",
        gatewayCli: "Gateway CLI",
        auth: "Auth",
        sandboxRuntime: "Sandbox runtime",
        sandboxRuntimeInitContainer: "Provisioned by init container",
        sandboxRuntimeBroker: "Provisioned by broker sidecar",
        sandboxRuntimeGatewayDownload: "Provisioned by Gateway",
        sandboxRuntimeNotReady:
          "Not ready: lark-cli may be missing at chat time",
        notInstalled: "Not installed",
        skillsInstalled: (installed, expected) =>
          `${installed}/${expected} skills installed`,
        installedVersion: (version) => `Installed: ${version}`,
        updateAvailable: (version) =>
          `Update available: ${version}. Admin reinstall updates the managed Gateway CLI and skill pack`,
        runtimeVersionMismatch:
          "Skill pack version differs from the Gateway runtime lark-cli; admin reinstall attempts to update the managed Gateway CLI and realign the skill pack",
        authNotConfigured: "Not connected",
        authConfigured: "Credentials configured (not live-verified)",
        authConfiguredFor: (user) =>
          `${user} · credentials configured (not live-verified)`,
        connect: "Connect Lark",
        authStarting: "Opening connection link...",
        checkingConnection: "Checking connection...",
        connectedAction: "Reconnect Lark",
        requestPermissions: "Request permissions",
        alreadyConnected:
          "Lark is already connected. If authorization expires, refresh the status and reconnect.",
        changeAppButton: "Change Lark app",
        changeAppTitle: "Switch to a different Lark app",
        changeAppDescription:
          "Point your MomoBot account at a different Lark/Feishu app. This only affects your account; other users aren't changed.",
        changeAppIdLabel: "App ID",
        changeAppSecretLabel: "App Secret",
        changeAppAuthResetNote:
          "Switching revokes the previous app's authorization. You'll authorize the new app next.",
        changeAppSubmit: "Switch app",
        changeAppReRegister: "Re-register in browser",
        changeAppSwitched:
          "Lark app switched. Reconnect to authorize the new app.",
        brandFeishu: "Feishu",
        brandLark: "Lark",
        connectionStarted: "Connection link opened",
        connectionReady: "Connection is ready. Opening authorization...",
        authStarted:
          "Authorization page opened. MomoBot will detect completion automatically.",
        authorizationStillPending:
          "Authorization isn't complete yet. Finish it in the browser; MomoBot keeps checking automatically. You can click \"I completed authorization\" if the page doesn't update.",
        permissionTitle: "Authorization scope",
        permissionDescription:
          "By default, MomoBot only completes the base sign-in and doesn't request any business permissions. Select the domains you need here; connected users can re-authorize to add more (scopes accumulate).",
        authDomains: {
          calendar: {
            label: "Calendar",
            description:
              "Events, free/busy, RSVP, and meeting-room scheduling.",
          },
          im: {
            label: "Messenger",
            description:
              "Send/reply messages, manage group chats, search history, download media.",
          },
          docs: {
            label: "Docs",
            description: "Create, read, update, and search documents.",
          },
          drive: {
            label: "Drive",
            description:
              "Upload/download files, search docs & wiki, manage comments.",
          },
          sheets: {
            label: "Sheets",
            description: "Read, write, append, find, and export spreadsheets.",
          },
          base: {
            label: "Base",
            description:
              "Bitable tables, fields, records, views, dashboards, and workflows.",
          },
          wiki: {
            label: "Wiki",
            description: "Knowledge spaces, nodes, and wiki documents.",
          },
          task: {
            label: "Tasks",
            description:
              "Tasks, task lists, subtasks, comments, and reminders.",
          },
          mail: {
            label: "Mail",
            description:
              "Browse, search, read, send, reply, forward, and manage drafts.",
          },
          vc: {
            label: "Meetings",
            description: "Meeting records, minutes artifacts, and recordings.",
          },
          minutes: {
            label: "Minutes",
            description: "Meeting minutes content and transcripts.",
          },
          note: {
            label: "Notes",
            description: "Meeting notes and related content.",
          },
          slides: {
            label: "Slides",
            description: "Presentations and slide content.",
          },
          markdown: {
            label: "Markdown",
            description:
              "Create, fetch, patch, and overwrite Drive-native .md files.",
          },
          mindnotes: {
            label: "Mind notes",
            description: "Mind notes content.",
          },
          contact: {
            label: "Contacts",
            description: "Look up users by name/email/phone and read profiles.",
          },
          approval: {
            label: "Approval",
            description:
              "Query and act on approval tasks; cancel and CC instances.",
          },
          attendance: {
            label: "Attendance",
            description: "Query personal attendance check-in records.",
          },
          okr: {
            label: "OKR",
            description:
              "Objectives, key results, alignments, indicators, and progress.",
          },
          event: {
            label: "Events",
            description: "Subscribe to and consume real-time platform events.",
          },
          apps: {
            label: "Apps",
            description:
              "Create Spark/Miaoda apps, publish sites, and manage access scope.",
          },
          all: {
            label: "All",
            description:
              "Request every business domain supported by lark-cli. Use this only when the missing permission is unclear.",
          },
        },
        customScopeLabel: "Exact OAuth scope",
        customScopePlaceholder: "For example calendar:calendar.event:read",
        customScopeDescription:
          "Advanced: if an error reports a missing scope, paste it here. Examples: calendar:calendar.event:read, calendar:calendar.free_busy:read.",
        openConnectionLinkTitle: "Continue connecting Lark",
        openConnectionLinkDescription:
          "The first connection needs one browser confirmation from Lark. Open the link below and finish the prompt, then return here to continue authorization.",
        openAuthLinkTitle: "Authorize Lark in your browser",
        openAuthLinkDescription:
          "Open the link below to authorize. MomoBot keeps checking automatically and will save the connection after approval.",
        waitingAuthTitle: "Waiting for Lark authorization",
        waitingAuthDescription:
          "Finish authorization in the browser page that just opened. MomoBot will update this panel automatically; the button below is only a fallback.",
        openAuthLink: "Open link",
        copyAuthLink: "Copy link",
        completeAuth: "I completed authorization",
        continueAuth: "I completed browser confirmation, continue",
        preparingAuthorization: "Preparing authorization...",
        completingAuth: "Checking...",
        authExpiresIn: (seconds) =>
          `This link expires in about ${seconds} seconds.`,
        installingTitle: "Installing official skill pack",
        installingDescription:
          "This usually finishes within 30 seconds; slower networks may take about 1 minute. The status refreshes automatically when installation completes.",
        installNextTitle: "Install the official skill pack first",
        installNextDescription:
          "After installation, /lark-doc, /lark-im, /lark-sheets and related skills appear in the skill index.",
        cliNextTitle: "Install Gateway CLI",
        cliNextDescription:
          "The skill pack is installed, but the Gateway can't find lark-cli. Admin reinstall attempts to download the managed Gateway CLI; offline deployments can use an image with @larksuite/cli built in.",
        configuredTitle: "Lark credentials are configured locally",
        configuredDescription:
          "Credentials are present, but their current validity hasn't been checked with Lark. Reconnect to refresh and live-verify authorization.",
        connectedTitle: "Lark authorization is live-verified",
        connectedDescription:
          "The current user's authorization was verified with Lark during this connection flow. Reconnect whenever you need to refresh it or add permissions.",
        authNextTitle: "Complete browser authorization next",
        authNextDescription:
          "Click “Connect Lark”; MomoBot checks the current status first and opens browser authorization only when disconnected or expired.",
      },
    },
    skills: {
      exportPrevious: "Previous 50 files",
      exportNotices: {
        skill_export_yaml_alias:
          "YAML aliases aren't supported for export. Replace aliases with explicit values in SKILL.md.",
        skill_export_yaml_complexity:
          "The YAML declarations are too deeply nested or complex to export.",
        skill_export_invalid_declaration:
          "A malformed credential declaration was omitted; inspect SKILL.md.",
        skill_export_link: "Linked files or directories can't be exported.",
        skill_export_unsupported_node:
          "Only ordinary files and directories are supported; hard links and special files can't be exported.",
        skill_export_invalid_path:
          "This path isn't portable or conflicts with another path.",
        skill_export_nested_skill:
          "Nested SKILL.md files aren't accepted by the installer.",
        skill_export_executable_binary:
          "Executable binaries aren't accepted by the installer.",
        skill_export_invalid_frontmatter:
          "SKILL.md must have valid declarations and its name must match the skill folder.",
        skill_export_sensitive_filename:
          "This filename may contain local credentials or repository metadata.",
        skill_export_platform_declarations:
          "Configure the declared tools and credentials in the destination environment.",
      },
      exportSkill: "Export",
      exportTitle: "Export skill",
      exportDescription: "Download the currently saved skill as a .skill file.",
      exportLoading: "Preparing file list…",
      exportFiles: "Files",
      exportDirectories: "Directories",
      exportSize: "Uncompressed size",
      exportContents: "Package contents",
      exportMore: "Next 50 files",
      exportRequirements: "Declared requirements",
      exportCompatibility: "Compatibility",
      exportTools: "Allowed tools",
      exportSecrets: "Credential names",
      exportOptional: "optional",
      exportRequired: "required",
      exportUndeclared: "Not declared",
      exportNone: "None",
      exportScope:
        "Includes all files inside this skill. Account settings, conversations and history outside the skill folder are excluded. Configure tools and credentials again on the destination.",
      exportWarnings: "Check package contents",
      exportWarningDescription:
        "These notices are based on filenames and declarations. Secrets written inside package files are included unchanged. This isn't a security scan.",
      exportBlocked: "This package can't be exported",
      exportDownload: "Download .skill",
      exportDownloading: "Preparing download…",
      exportHandedOff: "File handed to your browser for download.",
      exportChanged:
        "The skill changed. Refresh the file list before downloading.",
      exportRefresh: "Refresh file list",
      exportFailed: "Couldn't export this skill. Try again.",
      exportBusy: "Two exports are active. Try again shortly.",
      exportTimeout: "Preparing the package timed out. Try again shortly.",
      exportLimit: "The package exceeds an export limit.",
      exportNotFound:
        "This custom skill no longer exists. Refresh the skill list.",
      createSkill: "Create skill",
      emptyTitle: "No agent skill yet",
      emptyDescription:
        "Put your agent skill folders under the `/skills/custom` folder under the root folder of MomoBot.",
      emptyButton: "Create Your First Skill",
      adminRequired: "Admin privileges are required to manage agent skills.",
      installAdminRequired:
        "Admin privileges are required to install agent skills.",
      installFromFile: "Install .skill",
      installingArchive: "Installing...",
      invalidArchive: "Choose a file with the .skill extension.",
      archiveTooLarge: "The skill archive must be 100 MiB or smaller.",
      installFailed: "Failed to install the skill archive.",
    },
    notification: {
      title: "Notification",
      description:
        "MomoBot only sends a completion notification when the window isn't active. This is especially useful for long-running tasks so you can switch to other work and get notified when done.",
      requestPermission: "Request notification permission",
      deniedHint:
        "Notification permission was denied. You can enable it in your browser's site settings to receive completion alerts.",
      testButton: "Send test notification",
      testTitle: "MomoBot",
      testBody: "This is a test notification.",
      notSupported: "Your browser doesn't support notifications.",
      disableNotification: "Disable notification",
    },
    experience: {
      title: "Experience",
      description:
        "Choose how MomoBot talks to you and how much it asks. You can change this any time.",
      easyLabel: "Easy",
      easyTagline: "Guide me",
      easyDescription:
        "Plain language, short answers, and a few quick questions so MomoBot gets to know you.",
      mediumLabel: "Medium",
      mediumTagline: "Balanced",
      mediumDescription: "The current MomoBot experience, unchanged.",
      hardLabel: "Hard",
      hardTagline: "Expert",
      hardDescription:
        "Concise and technical, with more detail on the model and tools used.",
      chooserTitle: "How do you like to work?",
      chooserSubtitle:
        "Pick one to start. You can change this later in Settings.",
      chooserSkip: "Skip for now",
      saved: "Saved",
    },
    account: {
      profileTitle: "Profile",
      email: "Email",
      role: "Role",
      ssoProvider: "SSO",
      changePasswordTitle: "Change Password",
      changePasswordDescription: "Update your account password.",
      ssoPasswordDescription: "Password is managed by your SSO provider.",
      ssoPasswordMessage:
        "This account signs in with {provider}, so MomoBot can't manage or change its password here. Use your SSO provider's account settings instead.",
      currentPassword: "Current password",
      newPassword: "New password",
      confirmNewPassword: "Confirm new password",
      passwordMismatch: "New passwords don't match",
      passwordTooShort: "Password must be at least 8 characters",
      passwordChangedSuccess: "Password changed successfully",
      networkError: "Network error. Please try again.",
      updating: "Updating...",
      updatePassword: "Update Password",
      signOut: "Sign Out",
    },
    security: {
      title: "Two-factor authentication",
      description:
        "Add a second step when you sign in with a password, using an authenticator app.",
      statusEnabled: "Two-factor authentication is on.",
      statusDisabledDescription:
        "It's off. Turn it on for an extra layer of protection.",
      enableButton: "Turn on two-factor authentication",
      disableButton: "Turn off two-factor authentication",
      enrollScanTitle: "Scan this code",
      enrollScanInstructions:
        "Scan the QR code with your authenticator app, or enter the key manually.",
      enrollManualEntryLabel: "Can't scan it? Enter this key manually:",
      enrollCodeLabel: "Enter the 6-digit code from your app",
      enrollCodePlaceholder: "123456",
      enrollConfirmButton: "Confirm and turn on",
      enrollCancelButton: "Cancel",
      enrollInvalidCode: "That code isn't valid. Check your app and try again.",
      recoveryCodesTitle: "Save your recovery codes",
      recoveryCodesDescription:
        "Each code works once, if you lose access to your authenticator app. Store them somewhere safe; you won't see them again.",
      recoveryCodesCopyButton: "Copy codes",
      recoveryCodesCopied: "Copied",
      recoveryCodesDoneButton: "I've saved these",
      disableTitle: "Turn off two-factor authentication",
      disablePasswordLabel: "Password",
      disableCodeLabel: "6-digit code",
      disableRecoveryCodeLabel: "Recovery code",
      disableUseRecoveryCodeLink: "Use a recovery code instead",
      disableUseCodeLink: "Use your authenticator app instead",
      disableSubmitButton: "Turn off",
      disableCancelButton: "Cancel",
      disableIncorrect: "That password or code isn't right.",
      networkError: "Network error. Please try again.",
    },
    acknowledge: {
      emptyTitle: "Acknowledgements",
      emptyDescription: "Credits and acknowledgements will show here.",
    },
  },
  login: {
    signInTitle: "Sign in to MomoBot",
    createAccountTitle: "Create your MomoBot account",
    email: "Email",
    emailPlaceholder: "you@example.com",
    password: "Password",
    passwordPlaceholder: "•••••••",
    rememberMe: "Keep me signed in",
    rememberMeDescription:
      "Keep this browser session when possible. We store only your email, never your password.",
    pleaseWait: "Please wait...",
    signIn: "Sign in",
    createAccount: "Create Account",
    createAdminAccount: "Create admin account",
    adminSetupRequiredTitle: "Administrator setup is required",
    adminSetupRequiredDescription:
      "MomoBot needs an administrator account before new regular accounts can be created.",
    orContinueWith: "Or continue with",
    ssoHint:
      "If your account uses single sign-on, sign in with the option below instead.",
    continueWith: (provider: string) => `Continue with ${provider}`,
    noAccountSignUp: "Don't have an account? Sign up",
    haveAccountSignIn: "Already have an account? Sign in",
    backToHome: "← Back to home",
    networkError: "Network error. Please try again.",
    serviceUnavailableTitle: "Service temporarily unavailable",
    serviceUnavailableDescription:
      "The Gateway is taking too long to respond. Check that it's running, then try again.",
    retry: "Try again",
    authFailed: "Authentication failed.",
    errors: {
      sso_failed: "SSO login failed. Please try again or use email login.",
      sso_cancelled: "SSO login was cancelled.",
      sso_account_exists:
        "An account with this email already exists. Please sign in with your password or contact your administrator.",
      sso_not_allowed:
        "SSO login isn't allowed for your account. Contact your administrator.",
    },
    mfaTitle: "Two-factor verification",
    mfaDescription: "Enter the 6-digit code from your authenticator app.",
    mfaCodePlaceholder: "123456",
    mfaRecoveryCodePlaceholder: "xxxxx-xxxxx",
    mfaUseRecoveryCode: "Use a recovery code instead",
    mfaUseCode: "Use your authenticator app instead",
    mfaVerifyButton: "Verify",
    mfaBackToLogin: "Back to sign in",
    mfaInvalidCode: "That code isn't valid. Please try again.",
  },
  commandCenter: {
    clientAgents: {
      title: "Agents",
      loading: "Loading agents…",
      empty: "No agents yet.",
      selectPlaceholder: "Add from template…",
      add: "Add",
      adding: "Adding…",
      addError: "Couldn't add that agent.",
    },
  },
  workflowPreparation: {
    title: "Reviewed source draft",
    description:
      "Prepare a bounded research-note proposal from the exact reviewed evidence file.",
    tag: "Preparation only",
    checking: "Checking workspace review status…",
    statusFailed:
      "Could not confirm the reviewed source status. Refresh and try again.",
    refresh: "Refresh status",
    unavailable: "No reviewed source binding is available in this workspace.",
    expired:
      "The source review is expired. A current owner-reviewed file is required.",
    uploadHint:
      "The upload is checked against the workspace’s pinned review. It stays in memory for this page only.",
    fileLabel: "Reviewed JSON file",
    fileSizeInvalid:
      "Choose a non-empty reviewed JSON file no larger than 48 KB.",
    selectedFile: (name, bytes) => `Selected file: ${name} · ${bytes} bytes`,
    preparing: "Preparing draft…",
    prepare: "Prepare unsent draft",
    clear: "Clear file and draft",
    limitations: "This prepares an unsent draft. Paid research remains off.",
    unsent: "Unsent proposal",
    synthetic: "synthetic evidence",
    reviewed: "reviewed evidence",
    brief: "Brief",
    question: "Research question",
    sources: "Source excerpts",
    context: "Knowledge context and limitations",
    sourceReview: "Review the sources and dates before using this draft.",
    scopeChanged:
      "The workspace changed. Refresh the review status before uploading again.",
    reviewExpired:
      "This review has expired or changed. Load a current reviewed source file.",
    failed:
      "The reviewed evidence could not be prepared. Recheck the workspace and current review.",
  },
  onboarding: {
    stepOf: "Step {step} of 3",
    roleTitle: "Welcome to MomoBot. What do you do?",
    prefilled:
      "We filled this in from your team profile. Fix anything that's off.",
    roleLabel: "Your role",
    teamLabel: "Your team",
    clients: "Clients you work on:",
    continue: "Continue",
    toolsTitle: "Which tools do you use every day?",
    toolsHint:
      "Pick everything you open on a normal day. MomoBot connects to these next.",
    otherLabel: "Anything else? (optional)",
    connectTitle: "Connect your tools",
    connectHint:
      "Each tool connects with your own account. Ones that aren't ready yet get requested for you.",
    connected: "Connected",
    comingSoon: "Coming soon",
    linkSlack: "Link Slack DMs",
    request: "Request access",
    requested: "Requested",
    skip: "Skip",
    skipped: "Skipped",
    finish: "Finish and start in Easy mode",
    pinnedGroup: "Most used",
    searchLabel: "Search plugins",
    noMatch: 'No plugin matches. Add it under "Anything else".',
    shared: "Ready for everyone",
  },
};
