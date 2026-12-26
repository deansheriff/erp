"""Imports every model module so Base.metadata is complete (Alembic, schema tests).

Add each new module's models here.
"""

from app.audit.models import AuditLog
from app.authz.models import (
    AuthzState,
    Delegation,
    PermissionRow,
    Role,
    RoleAssignment,
    RoleGrant,
)
from app.core.numbering import NumberSequence
from app.files.models import FileLink, StorageSettings, StoredFile
from app.identity.models import (
    ApiKey,
    Installation,
    LoginAttempt,
    MfaRecoveryCode,
    SecuritySettings,
    User,
    UserSession,
    UserToken,
)
from app.mail.models import MailOutbox, MailSettings
from app.modules.agents.models import Agent, AgentDraft, AgentSettings, AgentTask, TaskEvent
from app.modules.announcements.models import (
    Announcement,
    AnnouncementAttachment,
    AnnouncementRecipient,
)
from app.modules.assistant.models import (
    AssistantRequest,
    AssistantSettings,
    Policy,
    PolicyVersion,
)
from app.modules.assistant.models import (
    Passage as PolicyPassage,
)
from app.modules.attendance.models import (
    AttendanceCorrection,
    AttendanceLocation,
    AttendanceRecord,
    AttendanceSettings,
    ClockInReminder,
    OfflineClockEvent,
    OvertimeEntry,
    RosterEntry,
    ShiftAssignment,
    ShiftPattern,
)
from app.modules.chat.models import (
    Attachment as ChatAttachment,
)
from app.modules.chat.models import (
    ChatMember,
    ChatSettings,
)
from app.modules.chat.models import (
    Conversation as ChatConversation,
)
from app.modules.chat.models import (
    EmailNotice as ChatEmailNotice,
)
from app.modules.chat.models import (
    Mention as ChatMention,
)
from app.modules.chat.models import (
    Message as ChatMessage,
)
from app.modules.chat.models import (
    Pin as ChatPin,
)
from app.modules.chat.models import (
    Reaction as ChatReaction,
)
from app.modules.chatbot.models import (
    ChatbotAgentToken,
    ChatbotContact,
    ChatbotConversation,
    ChatbotInbox,
    ChatbotInboxBranch,
    ChatbotMessage,
    ChatbotNotice,
    ChatbotPanelLink,
    ChatbotPanelSession,
    ChatbotSettings,
    ChatbotTurn,
    ChatbotUsage,
    ChatbotWebhookEvent,
    KnowledgeFile,
    KnowledgePassage,
    KnowledgeVersion,
)
from app.modules.checks.models import CheckSettings, Warning, WarningRecord
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationInboxBranch,
    ConversationMessage,
    ConversationSettings,
)
from app.modules.expenses.models import (
    AdvanceRepayment,
    ExpenseCategory,
    ExpenseDocument,
    ExpenseJournal,
    ExpenseJournalLine,
    ExpenseLine,
    ExpenseSettings,
    ExpenseStep,
    PersonLimit,
)
from app.modules.finance.models import (
    Account,
    Allocation,
    AssetCategory,
    AssetChange,
    BankAccount,
    BankReconciliation,
    BankRule,
    BankStatement,
    BankTransfer,
    Bill,
    BillLine,
    Customer,
    DepreciationLine,
    DepreciationRun,
    FinanceSettings,
    FiscalPeriod,
    FiscalYear,
    FixedAsset,
    GoodsReceipt,
    GoodsReceiptLine,
    Journal,
    JournalLine,
    PurchaseLine,
    PurchaseOrder,
    Receipt,
    RecurringJournal,
    RecurringLine,
    SalesDocument,
    SalesLine,
    StampDutyType,
    StatementLine,
    Supplier,
    SupplierPayment,
    SupplierPaymentLine,
    TaxReturn,
    VatRate,
    WhtType,
)
from app.modules.fleet.models import (
    Booking,
    Driver,
    ExpiryAlert,
    FleetSettings,
    FuelLog,
    Incident,
    IncidentPhoto,
    Maintenance,
    ServicePlan,
    Vehicle,
    VehicleDocument,
)
from app.modules.forecasts.models import ForecastSettings
from app.modules.hr.models import (
    ChangeRequest,
    Checklist,
    ChecklistTask,
    ChecklistTemplate,
    ChecklistTemplateTask,
    DocumentCategory,
    Employee,
    EmployeeDocument,
    EmployeeExit,
)
from app.modules.inventory.models import (
    Bin,
    CostLayer,
    Item,
    ItemCategory,
    ItemValue,
    Lot,
    LowStockAlert,
    MaterialRequest,
    MaterialRequestLine,
    Serial,
    StockBalance,
    StockCount,
    StockCountLine,
    StockDocument,
    StockDocumentLine,
    StockMove,
    Unit,
    Warehouse,
)
from app.modules.leave.models import (
    EntitlementRule,
    LeaveAdjustment,
    LeaveDecision,
    LeaveRequest,
    LeaveType,
    PublicHoliday,
)
from app.modules.payroll.models import (
    EmployeeDeduction,
    EmployeePay,
    EmployeePayAmount,
    PayComponent,
    PayGroup,
    PayrollAccounts,
    PayrollBank,
    PayrollJournal,
    PayrollJournalLine,
    PayrollRun,
    Payslip,
    PayslipLine,
    RentDeclaration,
    SalaryStructure,
    StaffLoan,
    StatutorySet,
    StructureComponent,
    TaxBand,
)
from app.modules.pos.models import (
    Approval as PosApproval,
)
from app.modules.pos.models import (
    Barcode as PosBarcode,
)
from app.modules.pos.models import (
    BotOrder as PosBotOrder,
)
from app.modules.pos.models import (
    BranchPrice as PosBranchPrice,
)
from app.modules.pos.models import (
    BranchSettings as PosBranchSettings,
)
from app.modules.pos.models import (
    ClosedDate as PosClosedDate,
)
from app.modules.pos.models import (
    DeliveryZone as PosDeliveryZone,
)
from app.modules.pos.models import (
    DiningTable as PosDiningTable,
)
from app.modules.pos.models import (
    DiscountPreset as PosDiscountPreset,
)
from app.modules.pos.models import (
    KitchenTicket as PosKitchenTicket,
)
from app.modules.pos.models import (
    LoyaltyEntry as PosLoyaltyEntry,
)
from app.modules.pos.models import (
    Modifier as PosModifier,
)
from app.modules.pos.models import (
    ModifierGroup as PosModifierGroup,
)
from app.modules.pos.models import (
    OfflineSale as PosOfflineSale,
)
from app.modules.pos.models import (
    OpeningHours as PosOpeningHours,
)
from app.modules.pos.models import (
    Order as PosOrder,
)
from app.modules.pos.models import (
    OrderLine as PosOrderLine,
)
from app.modules.pos.models import (
    Payment as PosPayment,
)
from app.modules.pos.models import (
    PosSettings,
)
from app.modules.pos.models import (
    Product as PosProduct,
)
from app.modules.pos.models import (
    ProductModifierGroup as PosProductModifierGroup,
)
from app.modules.pos.models import (
    RecipeLine as PosRecipeLine,
)
from app.modules.pos.models import (
    Refund as PosRefund,
)
from app.modules.pos.models import (
    RefundLine as PosRefundLine,
)
from app.modules.pos.models import (
    RefundPayment as PosRefundPayment,
)
from app.modules.pos.models import (
    Register as PosRegister,
)
from app.modules.pos.models import (
    Sale as PosSale,
)
from app.modules.pos.models import (
    SaleLine as PosSaleLine,
)
from app.modules.pos.models import (
    Section as PosSection,
)
from app.modules.pos.models import (
    Shift as PosShift,
)
from app.modules.pos.models import (
    Shortfall as PosShortfall,
)
from app.modules.pos.models import (
    Station as PosStation,
)
from app.modules.pos.models import (
    SupervisorPin as PosSupervisorPin,
)
from app.modules.pos.models import (
    Tender as PosTender,
)
from app.modules.procurement.models import (
    ApprovalTier,
    ProcurementSettings,
    Quote,
    QuoteLine,
    Requisition,
    RequisitionLine,
    RequisitionStep,
    Rfq,
    RfqSupplier,
    SupplierRating,
)
from app.modules.projects.models import (
    BudgetAlert,
    BudgetLine,
    CostRate,
    Member,
    Milestone,
    Project,
    ProjectSettings,
    Task,
    TimeEntry,
    Timesheet,
)
from app.modules.recruitment.models import (
    Application,
    ApplicationAnswer,
    ApplicationAttempt,
    ApplicationCount,
    CandidateNote,
    Interview,
    InterviewPanelist,
    Job,
    JobQuestion,
    JobRequisition,
    Offer,
    RecruitmentSettings,
    RejectionEmail,
    Scorecard,
    StageChange,
)
from app.modules.support.models import (
    SlaTarget,
    SupportSettings,
    SupportTeam,
    TeamAgent,
    Ticket,
    TicketAttachment,
    TicketCategory,
    TicketComment,
)
from app.notifications.models import Notification, NotificationPreference
from app.org.models import (
    Branch,
    CostCentre,
    Department,
    Grade,
    Organization,
    OrgState,
    Position,
    PositionAssignment,
)
from app.sms.models import SmsOutbox

__all__ = [
    "Account",
    "AdvanceRepayment",
    "Agent",
    "AgentDraft",
    "AgentSettings",
    "AgentTask",
    "Allocation",
    "Announcement",
    "AnnouncementAttachment",
    "AnnouncementRecipient",
    "ApiKey",
    "Application",
    "ApplicationAnswer",
    "ApplicationAttempt",
    "ApplicationCount",
    "ApprovalTier",
    "AssetCategory",
    "AssetChange",
    "AssistantRequest",
    "AssistantSettings",
    "AttendanceCorrection",
    "AttendanceLocation",
    "AttendanceRecord",
    "AttendanceSettings",
    "AuditLog",
    "AuthzState",
    "BankAccount",
    "BankReconciliation",
    "BankRule",
    "BankStatement",
    "BankTransfer",
    "Bill",
    "BillLine",
    "Bin",
    "Booking",
    "Branch",
    "BudgetAlert",
    "BudgetLine",
    "CandidateNote",
    "ChangeRequest",
    "ChatAttachment",
    "ChatConversation",
    "ChatEmailNotice",
    "ChatMember",
    "ChatMention",
    "ChatMessage",
    "ChatPin",
    "ChatReaction",
    "ChatSettings",
    "ChatbotAgentToken",
    "ChatbotContact",
    "ChatbotConversation",
    "ChatbotInbox",
    "ChatbotInboxBranch",
    "ChatbotMessage",
    "ChatbotNotice",
    "ChatbotPanelLink",
    "ChatbotPanelSession",
    "ChatbotSettings",
    "ChatbotTurn",
    "ChatbotUsage",
    "ChatbotWebhookEvent",
    "CheckSettings",
    "Checklist",
    "ChecklistTask",
    "ChecklistTemplate",
    "ChecklistTemplateTask",
    "ClockInReminder",
    "ConversationChat",
    "ConversationInbox",
    "ConversationInboxBranch",
    "ConversationMessage",
    "ConversationSettings",
    "CostCentre",
    "CostLayer",
    "CostRate",
    "Customer",
    "Delegation",
    "Department",
    "DepreciationLine",
    "DepreciationRun",
    "DocumentCategory",
    "Driver",
    "Employee",
    "EmployeeDeduction",
    "EmployeeDocument",
    "EmployeeExit",
    "EmployeePay",
    "EmployeePayAmount",
    "EntitlementRule",
    "ExpenseCategory",
    "ExpenseDocument",
    "ExpenseJournal",
    "ExpenseJournalLine",
    "ExpenseLine",
    "ExpenseSettings",
    "ExpenseStep",
    "ExpiryAlert",
    "FileLink",
    "FinanceSettings",
    "FiscalPeriod",
    "FiscalYear",
    "FixedAsset",
    "FleetSettings",
    "ForecastSettings",
    "FuelLog",
    "GoodsReceipt",
    "GoodsReceiptLine",
    "Grade",
    "Incident",
    "IncidentPhoto",
    "Installation",
    "Interview",
    "InterviewPanelist",
    "Item",
    "ItemCategory",
    "ItemValue",
    "Job",
    "JobQuestion",
    "JobRequisition",
    "Journal",
    "JournalLine",
    "KnowledgeFile",
    "KnowledgePassage",
    "KnowledgeVersion",
    "LeaveAdjustment",
    "LeaveDecision",
    "LeaveRequest",
    "LeaveType",
    "LoginAttempt",
    "Lot",
    "LowStockAlert",
    "MailOutbox",
    "MailSettings",
    "Maintenance",
    "MaterialRequest",
    "MaterialRequestLine",
    "Member",
    "MfaRecoveryCode",
    "Milestone",
    "Notification",
    "NotificationPreference",
    "NumberSequence",
    "Offer",
    "OfflineClockEvent",
    "OrgState",
    "Organization",
    "OvertimeEntry",
    "PayComponent",
    "PayGroup",
    "PayrollAccounts",
    "PayrollBank",
    "PayrollJournal",
    "PayrollJournalLine",
    "PayrollRun",
    "Payslip",
    "PayslipLine",
    "PermissionRow",
    "PersonLimit",
    "Policy",
    "PolicyPassage",
    "PolicyVersion",
    "PosApproval",
    "PosBarcode",
    "PosBotOrder",
    "PosBranchPrice",
    "PosBranchSettings",
    "PosClosedDate",
    "PosDeliveryZone",
    "PosDiningTable",
    "PosDiscountPreset",
    "PosKitchenTicket",
    "PosLoyaltyEntry",
    "PosModifier",
    "PosModifierGroup",
    "PosOfflineSale",
    "PosOpeningHours",
    "PosOrder",
    "PosOrderLine",
    "PosPayment",
    "PosProduct",
    "PosProductModifierGroup",
    "PosRecipeLine",
    "PosRefund",
    "PosRefundLine",
    "PosRefundPayment",
    "PosRegister",
    "PosSale",
    "PosSaleLine",
    "PosSection",
    "PosSettings",
    "PosShift",
    "PosShortfall",
    "PosStation",
    "PosSupervisorPin",
    "PosTender",
    "Position",
    "PositionAssignment",
    "ProcurementSettings",
    "Project",
    "ProjectSettings",
    "PublicHoliday",
    "PurchaseLine",
    "PurchaseOrder",
    "Quote",
    "QuoteLine",
    "Receipt",
    "RecruitmentSettings",
    "RecurringJournal",
    "RecurringLine",
    "RejectionEmail",
    "RentDeclaration",
    "Requisition",
    "RequisitionLine",
    "RequisitionStep",
    "Rfq",
    "RfqSupplier",
    "Role",
    "RoleAssignment",
    "RoleGrant",
    "RosterEntry",
    "SalaryStructure",
    "SalesDocument",
    "SalesLine",
    "Scorecard",
    "SecuritySettings",
    "Serial",
    "ServicePlan",
    "ShiftAssignment",
    "ShiftPattern",
    "SlaTarget",
    "SmsOutbox",
    "StaffLoan",
    "StageChange",
    "StampDutyType",
    "StatementLine",
    "StatutorySet",
    "StockBalance",
    "StockCount",
    "StockCountLine",
    "StockDocument",
    "StockDocumentLine",
    "StockMove",
    "StorageSettings",
    "StoredFile",
    "StructureComponent",
    "Supplier",
    "SupplierPayment",
    "SupplierPaymentLine",
    "SupplierRating",
    "SupportSettings",
    "SupportTeam",
    "Task",
    "TaskEvent",
    "TaxBand",
    "TaxReturn",
    "TeamAgent",
    "Ticket",
    "TicketAttachment",
    "TicketCategory",
    "TicketComment",
    "TimeEntry",
    "Timesheet",
    "Unit",
    "User",
    "UserSession",
    "UserToken",
    "VatRate",
    "Vehicle",
    "VehicleDocument",
    "Warehouse",
    "Warning",
    "WarningRecord",
    "WhtType",
]
