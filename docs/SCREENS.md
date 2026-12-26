# Screens

<!-- Generated from design/stitch/screens.yaml by scripts/gen_screens_doc.py. Do not edit by hand. -->

Stitch project `2736752339961073788`, design system `assets/5eab0debd3b04eb5ac88fc259fd666ca`.

## Phase 1

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **App shell (sidebar, top bar, mobile bottom navigation)** (`core.shell`) | `GET /_dev/shell` | public (development preview only) | directory | Dean Sheriff (2026-11-17) |
| **Shared components gallery** (`core.components`) | `GET /_dev/components` | public (development preview only) | — | Dean Sheriff (2026-11-17) |
| **No access (403), not found (404) and server error (500) pages** (`core.system_pages`) | `GET /_dev/errors/{kind}` | public | — | Dean Sheriff (2026-11-17) |

## Phase 2

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Signed-in home** (`core.home`) | `GET /` | signed in | directory | Dean Sheriff (2026-11-18) |
| **First-run setup wizard (organisation, super admin, mail)** (`setup.wizard`) | `GET /setup` | public until installed, then closed (setup code required) | directory | Dean Sheriff (2026-11-18) |
| **Sign in** (`identity.login`) | `GET /login` | public | — | Dean Sheriff (2026-11-18) |
| **Two-step verification code and recovery code** (`identity.mfa_verify`) | `GET /login/verify` | signed in, awaiting two-step verification | — | Dean Sheriff (2026-11-18) |
| **Set up two-step verification and recovery codes** (`identity.mfa_enrol`) | `GET /login/two-step` | signed in, own account | — | Dean Sheriff (2026-11-18) |
| **Forgot password and choose a new password** (`identity.password_reset`) | `GET /forgot-password` | public (single-use emailed link) | — | Dean Sheriff (2026-11-18) |
| **Accept invitation and create account** (`identity.invite_accept`) | `GET /invite/{token}` | public (single-use emailed link) | directory | Dean Sheriff (2026-11-18) |
| **My security (password, two-step, devices, API keys)** (`identity.security`) | `GET /me/security` | signed in, own account | — | Dean Sheriff (2026-11-18) |
| **Users and invitations** (`admin.users`) | `GET /admin/users` | identity.user.read | directory | Dean Sheriff (2026-11-18) |
| **Mail (SMTP) settings** (`admin.mail`) | `GET /admin/mail` | system.mail.manage | — | Dean Sheriff (2026-11-18) |

## Phase 3

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Roles** (`admin.roles`) | `GET /admin/roles` | authz.role.read | — | Dean Sheriff (2026-11-18) |
| **Role editor (permission matrix and scopes)** (`admin.role_editor`) | `GET /admin/roles/{role_id}` | authz.role.read | — | Dean Sheriff (2026-11-18) |
| **A person's access (roles, delegations, effective permissions)** (`admin.user_access`) | `GET /admin/users/{user_id}/access` | identity.user.read | directory | Dean Sheriff (2026-11-18) |
| **My delegations** (`delegations`) | `GET /delegations` | signed in, own delegations | directory | Dean Sheriff (2026-11-18) |
| **Everyone's delegations** (`admin.delegations`) | `GET /admin/delegations` | authz.delegation.manage | directory | Dean Sheriff (2026-11-18) |
| **Audit log viewer** (`admin.audit`) | `GET /admin/audit` | audit.log.read | — | Dean Sheriff (2026-11-18) |

## Phase 4

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Org chart** (`hr.org_chart`) | `GET /hr/org-chart` | org.structure.read | directory | Dean Sheriff (2026-11-19) |
| **Position detail (holders, reports, reporting line)** (`hr.position`) | `GET /hr/positions/{position_id}` | org.structure.read | directory | Dean Sheriff (2026-11-19) |
| **Departments** (`hr.departments`) | `GET /hr/departments` | org.structure.read | — | Dean Sheriff (2026-11-19) |
| **Structure setup (branches, cost centres, grades)** (`hr.structure`) | `GET /hr/structure` | org.structure.read | — | Dean Sheriff (2026-11-19) |
| **People (directory)** (`hr.people`) | `GET /hr/people` | hr.employee.read | directory | Dean Sheriff (2026-11-19) |
| **Organisation details and document colours** (`admin.organisation`) | `GET /admin/organisation` | system.branding.manage | — | Dean Sheriff (2026-11-19) |

## Phase 5

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Files and storage** (`admin.files`) | `GET /admin/files` | files.file.manage | — | Dean Sheriff (2026-11-19) |

## Phase 6

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Employee profile** (`hr.employee`) | `GET /hr/people/{id}` | hr.employee.read | directory, personal, statutory, banking, compensation, sensitive | Dean Sheriff (2026-11-19) |
| **Add or edit a person** (`hr.employee_form`) | `GET /hr/people/new, GET /hr/people/{id}/edit` | hr.employee.create | directory, personal, statutory, banking | Dean Sheriff (2026-11-19) |
| **Change requests** (`hr.change_requests`) | `GET /hr/change-requests` | hr.employee.statutory.update | statutory, banking | Dean Sheriff (2026-11-19) |
| **Joiners and leavers** (`hr.checklists`) | `GET /hr/checklists` | login | directory | Dean Sheriff (2026-11-19) |
| **HR settings** (`hr.settings`) | `GET /hr/settings` | hr.settings.manage | — | Dean Sheriff (2026-11-19) |
| **Colleague directory** (`hr.directory`) | `GET /directory` | hr.employee.read | directory | Dean Sheriff (2026-11-19) |
| **My profile (self-service)** (`me.profile`) | `GET /me` | login | directory, personal, statutory, banking, compensation, sensitive | Dean Sheriff (2026-11-19) |

## Phase 7

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **My leave (self-service)** (`leave.my`) | `GET /leave` | leave.request.read | directory, sensitive | Dean Sheriff (2026-11-19) |
| **Request leave** (`leave.request`) | `GET /leave/new` | leave.request.create | directory | Dean Sheriff (2026-11-19) |
| **Leave approvals** (`leave.approvals`) | `GET /leave/approvals` | login | directory | Dean Sheriff (2026-11-19) |
| **Team leave calendar** (`leave.calendar`) | `GET /leave/calendar` | leave.request.read | directory | Dean Sheriff (2026-11-19) |
| **Leave balances** (`leave.balances`) | `GET /leave/balances` | leave.balance.read | directory | Dean Sheriff (2026-11-19) |
| **Leave settings** (`leave.settings`) | `GET /leave/settings` | leave.settings.manage | — | Dean Sheriff (2026-11-19) |
| **Clock in (self-service)** (`attendance.clock`) | `GET /attendance` | attendance.clock.use | directory, sensitive | Dean Sheriff (2026-11-20) |
| **Timesheet and corrections** (`attendance.timesheet`) | `GET /attendance/timesheet` | attendance.record.read | directory, sensitive | Dean Sheriff (2026-11-20) |
| **Team today** (`attendance.team`) | `GET /attendance/team` | attendance.record.read | directory, sensitive | Dean Sheriff (2026-11-20) |
| **Monthly attendance summary** (`attendance.summary`) | `GET /attendance/summary` | attendance.record.read | directory | Dean Sheriff (2026-11-20) |
| **Shifts and roster** (`attendance.roster`) | `GET /attendance/roster` | attendance.schedule.manage | directory | Dean Sheriff (2026-11-20) |
| **Attendance settings** (`attendance.settings`) | `GET /attendance/settings` | attendance.settings.manage | — | Dean Sheriff (2026-11-20) |

## Phase 8

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **My expenses (self-service)** (`expenses.my`) | `GET /expenses` | expenses.claim.create | directory | Dean Sheriff (2026-11-20) |
| **Expense claim or cash advance** (`expenses.document`) | `GET /expenses/{document_id}` | login | directory | Dean Sheriff (2026-11-20) |
| **Expense approvals** (`expenses.approvals`) | `GET /expenses/approvals` | login | directory | Dean Sheriff (2026-11-20) |
| **Expense payments** (`expenses.payments`) | `GET /expenses/payments` | expenses.claim.reimburse | directory | Dean Sheriff (2026-11-20) |
| **Expense settings** (`expenses.settings`) | `GET /expenses/settings` | expenses.settings.manage | — | Dean Sheriff (2026-11-20) |

## Phase 9

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Payroll runs** (`payroll.runs`) | `GET /payroll` | payroll.run.read | directory, compensation | Dean Sheriff (2026-11-20) |
| **Payroll run** (`payroll.run`) | `GET /payroll/runs/{run_id}` | payroll.run.read | directory, compensation | Dean Sheriff (2026-11-20) |
| **My payslips (self-service)** (`payroll.my`) | `GET /payslips` | payroll.payslip.read | compensation | Dean Sheriff (2026-11-20) |
| **People's pay** (`payroll.people`) | `GET /payroll/people` | payroll.pay.read | directory, compensation | Dean Sheriff (2026-11-20) |
| **Salary structures, components and pay groups** (`payroll.structures`) | `GET /payroll/structures` | payroll.structure.manage | — | Dean Sheriff (2026-11-20) |
| **Rent relief declarations** (`payroll.reliefs`) | `GET /payroll/reliefs` | payroll.relief.verify | directory, compensation | Dean Sheriff (2026-11-20) |
| **Payroll settings (statutory rates)** (`payroll.settings`) | `GET /payroll/settings` | payroll.settings.manage | — | Dean Sheriff (2026-11-20) |
| **Payroll remittances and files** (`payroll.remittances`) | `GET /payroll/remittances` | payroll.run.read | statutory, banking, compensation | Dean Sheriff (2026-11-20) |
| **Loans and salary advances** (`payroll.loans`) | `GET /payroll/loans` | payroll.loan.read | directory, compensation | Dean Sheriff (2026-11-20) |
| **Year-end tax certificates** (`payroll.certificates`) | `GET /payroll/certificates` | payroll.certificate.read | directory, statutory, compensation | Dean Sheriff (2026-11-20) |

## Phase 10

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Journals** (`finance.journals`) | `GET /finance/journals` | finance.journal.read | — | Dean Sheriff (2026-11-22) |
| **Journal (draft editor, held or posted)** (`finance.journal`) | `GET /finance/journals/{journal_id}` | finance.journal.read | — | Dean Sheriff (2026-11-22) |
| **Chart of accounts** (`finance.accounts`) | `GET /finance/accounts` | finance.account.read | — | Dean Sheriff (2026-11-22) |
| **Recurring journals** (`finance.recurring`) | `GET /finance/recurring` | finance.journal.read | — | Dean Sheriff (2026-11-22) |
| **Financial years and periods** (`finance.periods`) | `GET /finance/periods` | finance.journal.read | — | Dean Sheriff (2026-11-22) |
| **Financial reports** (`finance.reports`) | `GET /finance/reports` | finance.report.read | — | Dean Sheriff (2026-11-22) |
| **Customers** (`finance.customers`) | `GET /finance/customers` | finance.customer.read | — | Dean Sheriff (2026-11-22) |
| **One customer (balance, aging, statement, credit, reminders)** (`finance.customer`) | `GET /finance/customers/{customer_id}` | finance.customer.read | — | Dean Sheriff (2026-11-22) |
| **Sales (invoices, quotes, orders, credit notes, receipts)** (`finance.sales`) | `GET /finance/sales` | finance.sales.read | — | Dean Sheriff (2026-11-22) |
| **Quote, order, invoice or credit note** (`finance.sales_document`) | `GET /finance/sales/{document_id}` | finance.sales.read | — | Dean Sheriff (2026-11-26) |
| **Record or view a receipt** (`finance.receipt`) | `GET /finance/receipts/{receipt_id}` | finance.sales.read | — | Dean Sheriff (2026-11-22) |
| **Receivables aging** (`finance.aging`) | `GET /finance/aging` | finance.customer.read | — | Dean Sheriff (2026-11-22) |
| **Tax settings** (`finance.tax`) | `GET /finance/tax` | finance.tax.read | — | Dean Sheriff (2026-11-22) |
| **Tax returns** (`finance.tax_returns`) | `GET /finance/tax/returns` | finance.tax.read | — | Dean Sheriff (2026-11-22) |
| **Suppliers** (`finance.suppliers`) | `GET /finance/suppliers` | finance.supplier.read | — | Dean Sheriff (2026-11-22) |
| **One supplier (owed, aging, bills, orders, bank details)** (`finance.supplier`) | `GET /finance/suppliers/{supplier_id}` | finance.supplier.read | — | Dean Sheriff (2026-11-22) |
| **Purchases (bills, purchase orders, debit notes, payments)** (`finance.purchases`) | `GET /finance/purchases` | finance.purchase.read | — | Dean Sheriff (2026-11-22) |
| **Purchase order and goods received** (`finance.purchase_order`) | `GET /finance/purchase-orders/{order_id}` | finance.purchase.read | — | Dean Sheriff (2026-11-26) |
| **Supplier bill or debit note, with the three-way match** (`finance.bill`) | `GET /finance/bills/{bill_id}` | finance.purchase.read | — | Dean Sheriff (2026-11-26) |
| **Prepare or view a supplier payment** (`finance.payment`) | `GET /finance/payments/{payment_id}` | finance.purchase.read | — | Dean Sheriff (2026-11-22) |
| **Payables aging** (`finance.payables_aging`) | `GET /finance/payables-aging` | finance.supplier.read | — | Dean Sheriff (2026-11-22) |
| **Banking (bank accounts and matching rules)** (`finance.bank_accounts`) | `GET /finance/banking` | finance.bank.read | — | Dean Sheriff (2026-11-26) |
| **One bank account (statement import and matching)** (`finance.bank_account`) | `GET /finance/banking/{bank_id}` | finance.bank.read | — | Dean Sheriff (2026-11-26) |
| **Bank reconciliation** (`finance.reconciliation`) | `GET /finance/reconciliations/{rec_id}` | finance.bank.read | — | Dean Sheriff (2026-11-26) |
| **Transfers between bank accounts** (`finance.transfers`) | `GET /finance/transfers` | finance.bank.read | — | Dean Sheriff (2026-11-26) |
| **Fixed asset register (totals, assets from bills, ledger comparison)** (`finance.assets`) | `GET /finance/assets` | finance.asset.read | — | Dean Sheriff (2026-11-26) |
| **One fixed asset (figures, depreciation, revaluations and disposals)** (`finance.asset`) | `GET /finance/assets/{asset_id}` | finance.asset.read | — | Dean Sheriff (2026-11-26) |
| **Depreciation runs** (`finance.depreciation`) | `GET /finance/depreciation` | finance.asset.read | — | Dean Sheriff (2026-11-26) |
| **Asset categories and fixed asset settings** (`finance.asset_categories`) | `GET /finance/assets/categories` | finance.asset.read | — | Dean Sheriff (2026-11-26) |
| **Register or edit a fixed asset** (`finance.asset_form`) | `GET /finance/assets/new` | finance.asset.manage | — | Dean Sheriff (2026-11-26) |

## Phase 11

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Inventory items (stock value, low stock, the item list)** (`inventory.items`) | `GET /inventory/items` | inventory.item.read | — | Dean Sheriff (2026-11-26) |
| **One inventory item (stock by location, serials, stock ledger, details)** (`inventory.item`) | `GET /inventory/items/{item_id}` | inventory.item.read | — | Dean Sheriff (2026-11-26) |
| **Inventory setup (warehouses and bins, item categories, units)** (`inventory.setup`) | `GET /inventory/setup` | inventory.item.read | — | Dean Sheriff (2026-11-26) |
| **Stock movements and counts** (`inventory.movements`) | `GET /inventory/movements` | inventory.item.read | — | Dean Sheriff (2026-11-26) |
| **One issue, transfer or adjustment** (`inventory.movement`) | `GET /inventory/movements/{document_id}` | inventory.item.read | — | Dean Sheriff (2026-11-26) |
| **A stock count sheet** (`inventory.count`) | `GET /inventory/counts/{count_id}` | inventory.item.read | — | Dean Sheriff (2026-11-26) |
| **Material requests** (`inventory.requests`) | `GET /inventory/requests` | inventory.request.read | — | Dean Sheriff (2026-11-26) |
| **One material request (draft, decision, issue)** (`inventory.request`) | `GET /inventory/requests/{request_id}` | inventory.request.read | — | Dean Sheriff (2026-11-26) |
| **Purchase requisitions** (`procurement.requisitions`) | `GET /procurement/requisitions` | procurement.requisition.read | — | Dean Sheriff (2026-11-26) |
| **One purchase requisition (draft, approvals, starting the RFQ)** (`procurement.requisition`) | `GET /procurement/requisitions/{requisition_id}` | procurement.requisition.read | — | Dean Sheriff (2026-11-26) |
| **Requests for quotation** (`procurement.rfqs`) | `GET /procurement/rfqs` | procurement.rfq.read | — | Dean Sheriff (2026-11-26) |
| **One RFQ (suppliers, quote comparison, award and order)** (`procurement.rfq`) | `GET /procurement/rfqs/{rfq_id}` | procurement.rfq.read | — | Dean Sheriff (2026-11-26) |
| **Record a supplier quote** (`procurement.quote`) | `GET /procurement/rfqs/{rfq_id}/quotes/{supplier_id}` | procurement.rfq.manage | — | Dean Sheriff (2026-11-26) |
| **Supplier performance** (`procurement.suppliers`) | `GET /procurement/suppliers` | procurement.rfq.read | — | Dean Sheriff (2026-11-26) |
| **One supplier's performance and ratings** (`procurement.supplier`) | `GET /procurement/suppliers/{supplier_id}` | procurement.rfq.read | — | Dean Sheriff (2026-11-26) |
| **Procurement settings (approval tiers and quotes)** (`procurement.settings`) | `GET /procurement/settings` | procurement.settings.manage | — | Dean Sheriff (2026-11-26) |
| **Projects** (`projects.list`) | `GET /projects` | projects.time.log | — | Dean Sheriff (2026-11-26) |
| **One project (figures, budget, plan, team, ledger lines)** (`projects.project`) | `GET /projects/{project_id}` | projects.time.log | — | Dean Sheriff (2026-11-26) |
| **Set up or change a project** (`projects.project_form`) | `GET /projects/new` | projects.project.create | — | Dean Sheriff (2026-11-26) |
| **One project task** (`projects.task`) | `GET /projects/tasks/{task_id}` | projects.project.create | — | Dean Sheriff (2026-11-26) |
| **My weekly timesheet** (`projects.timesheet`) | `GET /projects/timesheet` | projects.time.log | — | Dean Sheriff (2026-11-26) |
| **Time approvals** (`projects.approvals`) | `GET /projects/approvals` | projects.time.approve | — | Dean Sheriff (2026-11-26) |
| **Project profitability** (`projects.profitability`) | `GET /projects/profitability` | projects.project.read | — | Dean Sheriff (2026-11-26) |
| **Project settings and hourly cost rates** (`projects.settings`) | `GET /projects/settings` | projects.settings.manage | — | Dean Sheriff (2026-11-26) |
| **Support tickets** (`support.tickets`) | `GET /support` | support.ticket.read | — | Dean Sheriff (2026-11-27) |
| **One support ticket (conversation, assignment, SLA)** (`support.ticket`) | `GET /support/{ticket_id}` | support.ticket.read | — | Dean Sheriff (2026-11-27) |
| **Raise a support ticket** (`support.ticket_new`) | `GET /support/new` | support.ticket.create | — | Dean Sheriff (2026-11-27) |
| **SLA report** (`support.sla_report`) | `GET /support/report` | support.report.read | — | Dean Sheriff (2026-11-27) |
| **Support settings (teams, categories, SLA targets, hours)** (`support.settings`) | `GET /support/settings` | support.settings.manage | — | Dean Sheriff (2026-11-27) |
| **My fleet (log fuel, book a pool vehicle, report an incident)** (`fleet.my`) | `GET /fleet` | fleet.vehicle.use | — | Dean Sheriff (2026-11-27) |
| **Vehicles** (`fleet.vehicles`) | `GET /fleet/vehicles` | fleet.vehicle.read | — | Dean Sheriff (2026-11-27) |
| **One vehicle (papers, service plans, fuel, incidents, costs)** (`fleet.vehicle`) | `GET /fleet/vehicles/{vehicle_id}` | fleet.vehicle.read | — | Dean Sheriff (2026-11-27) |
| **Add or edit a vehicle** (`fleet.vehicle_form`) | `GET /fleet/vehicles/new` | fleet.vehicle.manage | — | Dean Sheriff (2026-11-27) |
| **Vehicle bookings (approvals and what's booked)** (`fleet.bookings`) | `GET /fleet/bookings` | fleet.vehicle.manage | — | Dean Sheriff (2026-11-27) |
| **Vehicle incidents** (`fleet.incidents`) | `GET /fleet/incidents` | fleet.vehicle.use | — | Dean Sheriff (2026-11-27) |
| **One vehicle incident (photos, review and claim)** (`fleet.incident`) | `GET /fleet/incidents/{incident_id}` | fleet.vehicle.use | — | Dean Sheriff (2026-11-27) |
| **Drivers and their licences** (`fleet.drivers`) | `GET /fleet/drivers` | fleet.vehicle.read | — | Dean Sheriff (2026-11-27) |
| **Cost per vehicle** (`fleet.costs`) | `GET /fleet/costs` | fleet.cost.read | — | Dean Sheriff (2026-11-27) |
| **Fleet settings (alert lead times, fuel efficiency check)** (`fleet.settings`) | `GET /fleet/settings` | fleet.vehicle.manage | — | Dean Sheriff (2026-11-27) |

## Phase 12

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Chat (conversation list and the open conversation)** (`chat.home`) | `GET /chat` | chat.conversation.use | — | Dean Sheriff (2026-11-27) |
| **New conversation (direct message or group)** (`chat.new`) | `GET /chat/new` | chat.conversation.use | — | Dean Sheriff (2026-11-27) |
| **Conversation details (members, pins, files)** (`chat.details`) | `GET /chat/{conversation_id}/details` | chat.conversation.use | — | Dean Sheriff (2026-11-27) |
| **Chat settings (edit window, unread emails, retention)** (`chat.settings`) | `GET /chat/settings` | chat.settings.manage | — | Dean Sheriff (2026-11-27) |

## Phase 13

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Settings hub** (`core.settings`) | `GET /settings` | signed in (lists only the pages the person may open) | — | pending |
| **Ask about policies (checked quotes)** (`assistant.home`) | `GET /assistant` | assistant.policy.ask | — | Dean Sheriff (2026-11-27) |
| **Job description and interview question drafts** (`assistant.hiring`) | `GET /assistant/hiring` | assistant.hiring.draft | — | Dean Sheriff (2026-11-27) |
| **Appraisal evidence summary (never a rating)** (`assistant.evidence`) | `GET /assistant/evidence` | assistant.evidence.summarise | — | Dean Sheriff (2026-11-27) |
| **Policy library** (`assistant.policies`) | `GET /assistant/policies` | assistant.policy.ask | — | Dean Sheriff (2026-11-27) |
| **Your assistant history** (`assistant.history`) | `GET /assistant/history` | assistant.policy.ask | — | Dean Sheriff (2026-11-27) |
| **AI assistant settings, opt-in and usage** (`assistant.settings`) | `GET /assistant/settings` | system.ai.manage | — | Dean Sheriff (2026-11-27) |

## Phase 14

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Inbox (notifications)** (`core.inbox`) | `GET /notifications` | signed in (own notifications only) | — | Dean Sheriff (2026-12-01) |
| **Approvals inbox** (`core.approvals`) | `GET /approvals` | signed in (lists only what the person may decide) | — | Dean Sheriff (2026-12-01) |
| **Announcements** (`announcements.list`) | `GET /announcements` | signed in (what was sent to you, and what you posted) | directory | Dean Sheriff (2026-12-02) |
| **Post an announcement** (`announcements.post`) | `GET /announcements/new` | announcements.announcement.post | directory | Dean Sheriff (2026-12-02) |
| **Announcement** (`announcements.detail`) | `GET /announcements/{id}` | signed in (a recipient, or the poster) | directory | Dean Sheriff (2026-12-02) |
| **Connect to your organisation** (`app.server`) | `app /setup` | public (before sign-in) | directory | Dean Sheriff (2026-12-02) |
| **Sign in** (`app.sign_in`) | `app /sign-in` | public | directory | Dean Sheriff (2026-12-02) |
| **Two-step code** (`app.two_step`) | `app /two-step` | signed in, two-step pending | directory | Dean Sheriff (2026-12-02) |
| **Unlock** (`app.unlock`) | `app /unlock` | signed in | directory | Dean Sheriff (2026-12-02) |
| **Today** (`app.today`) | `app /` | signed in | directory | Dean Sheriff (2026-12-02) |
| **Clock in** (`app.clock`) | `app /clock` | attendance.clock.use | directory | Dean Sheriff (2026-12-02) |
| **My attendance** (`app.attendance_history`) | `app /attendance` | attendance.record.read | directory | Dean Sheriff (2026-12-02) |
| **Request a correction** (`app.correction_new`) | `app /correction` | attendance.correction.request | directory | Dean Sheriff (2026-12-02) |
| **Team today** (`app.team_today`) | `app /team` | attendance.record.read | directory | Dean Sheriff (2026-12-02) |
| **Inbox** (`app.inbox`) | `app /inbox` | signed in (own notifications) | directory | Dean Sheriff (2026-12-02) |
| **Approvals** (`app.approvals`) | `app /approvals` | signed in (decisions waiting for them) | directory | Dean Sheriff (2026-12-02) |
| **Announcements** (`app.announcements`) | `app /announcements` | signed in | directory | Dean Sheriff (2026-12-02) |
| **Announcement** (`app.announcement`) | `app /announcements/{id}` | signed in (a recipient, or the poster) | directory | Dean Sheriff (2026-12-02) |
| **Post an announcement** (`app.announcement_new`) | `app /announcements/new` | announcements.announcement.post | directory | Dean Sheriff (2026-12-02) |
| **Acknowledgements** (`app.announcement_acks`) | `app /announcements/acks/{id}` | the poster | directory | Dean Sheriff (2026-12-02) |
| **Me** (`app.me`) | `app /me` | signed in | directory | Dean Sheriff (2026-12-02) |
| **Security** (`app.security`) | `app /security` | signed in (own sessions) | directory | Dean Sheriff (2026-12-02) |
| **Notifications** (`app.notification_settings`) | `app /notification-settings` | signed in | directory | Dean Sheriff (2026-12-02) |
| **More** (`app.more`) | `app /more` | signed in | directory | Dean Sheriff (2026-12-02) |
| **Approval** (`app.approval`) | `app /approval/{kind}/{id}` | signed in (the request's decider) | directory | Dean Sheriff (2026-12-02) |
| **Leave** (`app.leave`) | `app /leave` | leave.request.read | directory | Dean Sheriff (2026-12-02) |
| **Request leave** (`app.leave_new`) | `app /leave/new` | leave.request.create | directory | Dean Sheriff (2026-12-02) |
| **Payslips** (`app.payslips`) | `app /payslips` | payroll.payslip.read | directory | Dean Sheriff (2026-12-02) |
| **Payslip** (`app.payslip`) | `app /payslips/{id}` | payroll.payslip.read | directory | Dean Sheriff (2026-12-02) |
| **My expenses** (`app.expenses`) | `app /expenses` | expenses.claim.read | directory | Dean Sheriff (2026-12-02) |
| **New claim** (`app.expense_new`) | `app /expenses/new` | expenses.claim.create | directory | Dean Sheriff (2026-12-02) |
| **Claim** (`app.expense`) | `app /expenses/{id}` | expenses.claim.read | directory | Dean Sheriff (2026-12-02) |
| **People** (`app.directory`) | `app /people` | hr.employee.read | directory | Dean Sheriff (2026-12-02) |
| **Colleague** (`app.person`) | `app /people/{id}` | hr.employee.read | directory | Dean Sheriff (2026-12-02) |
| **Chats** (`app.chat_list`) | `app /chat` | chat.conversation.use | directory | Dean Sheriff (2026-12-02) |
| **Conversation** (`app.chat_conversation`) | `app /chat/{id}` | chat.conversation.use (a member) | directory | Dean Sheriff (2026-12-02) |
| **New chat** (`app.chat_new`) | `app /chat/new` | chat.conversation.use | directory | Dean Sheriff (2026-12-02) |
| **Chat details** (`app.chat_details`) | `app /chat/details/{id}` | chat.conversation.use (a member) | directory | Dean Sheriff (2026-12-02) |
| **Ask about a policy** (`app.assistant`) | `app /assistant` | assistant.policy.ask | directory | Dean Sheriff (2026-12-02) |

## Phase 15

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **POS setup (tills, tenders, branches, discount presets, accounts, loyalty, texts, the restaurant bot)** (`pos.setup`) | `GET /pos/setup` | pos.settings.manage | sensitive | Dean Sheriff (2026-12-05) |
| **A branch's POS settings (restaurant, cash account, opening hours, closed dates, charges)** (`pos.branch`) | `GET /pos/setup/branches/{branch_id}` | pos.settings.manage | — | Dean Sheriff (2026-12-05) |
| **Products (sections, prices, barcodes, availability per branch)** (`pos.products`) | `GET /pos/products` | pos.catalogue.manage | — | Dean Sheriff (2026-12-05) |
| **Add or edit a product (stock, recipe or service; station and modifier groups from 15d)** (`pos.product_form`) | `GET /pos/products/new` | pos.catalogue.manage | — | Dean Sheriff (2026-12-05) |
| **My supervisor PIN** (`pos.pin`) | `GET /pos/pin` | pos.till.supervise (own PIN) | — | Dean Sheriff (2026-12-05) |
| **Tills and shifts (open a shift with a float, go to your till, the shifts)** (`pos.home`) | `GET /pos` | pos.sale.create or pos.report.read | directory | Dean Sheriff (2026-12-05) |
| **The till (search and scan, cart, customer, payment dialog)** (`pos.till`) | `GET /pos/till/{register_id}` | pos.sale.create (the shift's cashier) | directory | Dean Sheriff (2026-12-05) |
| **Sale complete, with the receipt (print, PDF, email)** (`pos.sale_complete`) | `GET /pos/sales/{sale_id}/done` | the sale's cashier, or pos.report.read within scope | directory | Dean Sheriff (2026-12-05) |
| **Close shift (blind cash count; waits for sales kept offline)** (`pos.shift_close`) | `GET /pos/shifts/{shift_id}/close` | pos.sale.create (the shift's cashier) | — | Dean Sheriff (2026-12-05) |
| **A shift (cash, takings by tender, the journal, approval)** (`pos.shift`) | `GET /pos/shifts/{shift_id}` | the shift's cashier, or pos.report.read within scope | directory | Dean Sheriff (2026-12-05) |
| **Sales** (`pos.sales`) | `GET /pos/sales` | pos.report.read within scope, or pos.sale.create (your own) | directory | Dean Sheriff (2026-12-05) |
| **A sale (lines, payments, receipt, shift, stock)** (`pos.sale`) | `GET /pos/sales/{sale_id}` | pos.report.read within scope, or the sale's cashier | directory | Dean Sheriff (2026-12-05) |
| **Refund a sale (lines back, money back by tender, reason, supervisor PIN)** (`pos.refund`) | `GET /pos/sales/{sale_id}/refund` | pos.sale.create (with an open shift at the sale's branch) | directory | Dean Sheriff (2026-12-05) |
| **Approvals (discounts, overrides, refunds, loyalty redemptions, wrong PINs)** (`pos.approvals`) | `GET /pos/approvals` | pos.report.read within scope | directory | Dean Sheriff (2026-12-05) |
| **Kitchen stations and modifier groups** (`pos.modifiers`) | `GET /pos/modifiers` | pos.catalogue.manage | — | Dean Sheriff (2026-12-05) |
| **The floor (tables by area, open tabs, orders ready to serve)** (`pos.floor`) | `GET /pos/floor` | pos.order.take (your branch) | directory | Dean Sheriff (2026-12-05) |
| **A tab (menu, options, rounds, send to the kitchen, bill, voids)** (`pos.tab`) | `GET /pos/orders/{order_id}` | pos.order.take (the order's branch) | directory | Dean Sheriff (2026-12-05) |
| **A tab's bill, for printing** (`pos.bill`) | `GET /pos/orders/{order_id}/bill` | pos.order.take (the order's branch) | — | Dean Sheriff (2026-12-05) |
| **The kitchen screen (tickets by station, new to preparing to ready to done)** (`pos.kitchen`) | `GET /pos/kitchen` | pos.kitchen.use (your branch) | — | Dean Sheriff (2026-12-05) |
| **Short stock (take out once on hand, or dismiss with a reason)** (`pos.shortfalls`) | `GET /pos/shortfalls` | pos.shortfall.resolve | directory | Dean Sheriff (2026-12-05) |
| **Late offline sales (accept or reject sales a till kept offline too long)** (`pos.offline_sales`) | `GET /pos/offline` | pos.settings.manage | directory | Dean Sheriff (2026-12-05) |
| **Incoming bot orders at the till (accept to the kitchen, or reject with a reason)** (`pos.incoming`) | `GET /pos/till/{register_id}/incoming` | pos.sale.create (the till's open shift) | directory | Dean Sheriff (2026-12-05) |
| **Today (the POS home for managers)** (`pos.today`) | `GET /pos/today` | pos.report.read within scope | directory | Dean Sheriff (2026-12-05) |
| **Reports (sales grouped, tax and charges, shift history; CSV)** (`pos.reports`) | `GET /pos/reports` | pos.report.read within scope | directory | Dean Sheriff (2026-12-05) |

## Phase 16

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Chat bot settings (switch, Chatwoot connection, branch inboxes, rules and messages)** (`chatbot.settings`) | `GET /chatbot/settings` | chatbot.settings.manage | sensitive | Dean Sheriff (2026-12-06) |
| **Chat bot knowledge (files, import a document, try the search, deleted files)** (`chatbot.knowledge`) | `GET /chatbot/knowledge` | chatbot.knowledge.manage | — | Dean Sheriff (2026-12-06) |
| **A knowledge file (Markdown editor, sanitised preview, versions and rollback)** (`chatbot.knowledge_edit`) | `GET /chatbot/knowledge/{file_id}` | chatbot.knowledge.manage | — | Dean Sheriff (2026-12-06) |
| **Chat bot overview (switch, today's chats, handoffs by reason, unanswered questions, branches, webhook, AI spend, recent turns)** (`chatbot.overview`) | `GET /chatbot` | chatbot.report.read | sensitive | Dean Sheriff (2026-12-06) |
| **Chat bot Playground (ask the bot; simulate a chat, with the order it would send; real AI calls, nothing sent to Chatwoot or the till)** (`chatbot.playground`) | `GET /chatbot/playground` | chatbot.playground.use | — | Dean Sheriff (2026-12-06) |
| **Chatwoot panel (your Chatwoot token, confirm a panel's code, linked panels)** (`chatbot.panel_link`) | `GET /chatbot/panel-link` | chatbot.panel.use (your own token and panels) | sensitive | Dean Sheriff (2026-12-09) |
| **The chat bot's panel inside Chatwoot (link code; a conversation with the copilot, take over, send, memory)** (`chatbot.panel`) | `GET /chatbot/panel/` | public page; its data needs a linked panel's bearer token and chatbot.panel.use | sensitive | Dean Sheriff (2026-12-09) |
| **Chat bot customers (what the bot remembers; search by name or phone)** (`chatbot.customers`) | `GET /chatbot/customers` | chatbot.customer.manage | sensitive | Dean Sheriff (2026-12-09) |
| **A chat bot customer (memory, orders through the bot, chats, delete memory or everything)** (`chatbot.customer`) | `GET /chatbot/customers/{row_id}` | chatbot.customer.manage | sensitive | Dean Sheriff (2026-12-09) |
| **Chat bot analytics (chats, handoffs by reason, unanswered questions, orders, AI spend by day, branches; CSV)** (`chatbot.analytics`) | `GET /chatbot/analytics` | chatbot.report.read | sensitive | Dean Sheriff (2026-12-09) |

## Phase 17

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Job requisitions (summary, drafts, tabs by status, filters by department, branch and raiser)** (`recruitment.requisitions`) | `GET /hr/recruitment/requisitions` | recruitment.requisition.raise (HR sees every requisition; others the ones they raised or are hiring for) | directory | Dean Sheriff (2026-12-09) |
| **Raise or edit a requisition (an existing vacant position, a new position, or standalone)** (`recruitment.requisition_form`) | `GET /hr/recruitment/requisitions/new` | recruitment.requisition.raise (Team scope for a line manager's team; Organisation scope for any position or standalone) | directory, compensation | Dean Sheriff (2026-12-09) |
| **A requisition (the request, the position, the HR-only budget, the decision, the timeline)** (`recruitment.requisition`) | `GET /hr/recruitment/requisitions/{id}` | recruitment.requisition.raise | directory, compensation | Dean Sheriff (2026-12-09) |
| **Jobs (published, drafts and closed; filters; approved requisitions without a job)** (`recruitment.jobs`) | `GET /hr/recruitment/jobs` | recruitment.job.manage | directory | Dean Sheriff (2026-12-09) |
| **A job (the listing, description, screening questions with knock-outs, who sees it, scorecard criteria)** (`recruitment.job_form`) | `GET /hr/recruitment/jobs/{id}` | recruitment.job.manage | directory, compensation | Dean Sheriff (2026-12-09) |
| **Recruitment settings (stages, rejection emails and reasons, scorecard criteria, employment types, offers, keeping, careers page)** (`recruitment.settings`) | `GET /hr/recruitment/settings` | recruitment.settings.manage | — | Dean Sheriff (2026-12-09) |
| **Careers page (public; the organisation's open jobs with filters)** (`careers.list`) | `GET /careers` | public | — | Dean Sheriff (2026-12-09) |
| **A job on the careers page and its application form (public)** (`careers.job`) | `GET /careers/{slug}` | public | personal | Dean Sheriff (2026-12-09) |
| **Application sent (public confirmation; no email is sent)** (`careers.applied`) | `POST /careers/{slug}` | public | — | Dean Sheriff (2026-12-09) |
| **The careers privacy notice with its version (public)** (`careers.privacy`) | `GET /careers/privacy` | public | — | Dean Sheriff (2026-12-09) |
| **A job's applicants (list with stage tabs and bulk moves, or a board by stage)** (`recruitment.applicants`) | `GET /hr/recruitment/jobs/{id}/applicants` | recruitment.applicant.read (Self scope for the job's hiring manager; Organisation scope for HR) | personal | Dean Sheriff (2026-12-10) |
| **A candidate (contact, CV and cover letter, answers, notes, rejection email, stage history, other applications)** (`recruitment.candidate`) | `GET /hr/recruitment/applicants/{id}` | recruitment.applicant.read | personal, compensation | Dean Sheriff (2026-12-10) |
| **The rejection email's wording, with merge fields and a preview** (`recruitment.rejection_template`) | `GET /hr/recruitment/settings/emails/rejection` | recruitment.settings.manage | — | Dean Sheriff (2026-12-10) |
| **Withdrawing an application through the candidate's private link (public)** (`careers.withdraw`) | `GET /careers/withdraw/{token}` | public (a signed link) | — | Dean Sheriff (2026-12-10) |
| **Book or change an interview (when, length, how, where or the link, the panel, a message)** (`recruitment.interview_form`) | `GET /hr/recruitment/applicants/{id}/interviews/new` | recruitment.interview.manage (Self scope for the job's hiring manager) | directory, personal | Dean Sheriff (2026-12-10) |
| **An interview (details, the candidate's CV and answers, your scorecard, the panel's scorecards)** (`recruitment.interview`) | `GET /hr/recruitment/interviews/{id}` | recruitment.scorecard.submit (a seat on the panel) or recruitment.applicant.read for the job | personal | Dean Sheriff (2026-12-10) |
| **Your interviews (a card on the profile page, loaded on its own)** (`recruitment.my_interviews`) | `GET /hr/recruitment/interviews/mine` | signed in (empty without recruitment.scorecard.submit) | directory | Dean Sheriff (2026-12-10) |
| **The candidate's interview through their private link, with the calendar file and "I can't make it" (public)** (`careers.interview`) | `GET /careers/interview/{token}` | public (a signed link) | — | Dean Sheriff (2026-12-10) |
| **Draft or change an offer (position, start date, monthly gross salary, probation, work email, how long it's open, extra terms)** (`recruitment.offer_form`) | `GET /hr/recruitment/applicants/{id}/offers/new` | recruitment.offer.draft | personal, compensation | Dean Sheriff (2026-12-10) |
| **An offer, its letter (with the PDF), approving or sending it back, extending it, and the candidate's answer** (`recruitment.offer`) | `GET /hr/recruitment/offers/{id}` | recruitment.offer.draft or recruitment.offer.approve | personal, compensation | Dean Sheriff (2026-12-10) |
| **The offer letter's wording, with merge fields and a preview** (`recruitment.offer_template`) | `GET /hr/recruitment/settings/letters/offer` | recruitment.settings.manage | — | Dean Sheriff (2026-12-10) |
| **The candidate's offer through their private link, with the letter, accepting or declining (public)** (`careers.offer`) | `GET /careers/offer/{token}` | public (a signed link) | compensation | Dean Sheriff (2026-12-10) |
| **Jobs for employees (open jobs with internal-only ones, and their applications with a simple status and Withdraw)** (`recruitment.my_jobs`) | `GET /me/jobs` | recruitment.application.submit (Self, employed and not leaving) | directory | Dean Sheriff (2026-12-10) |
| **A job for employees, and applying with their HR record, the screening questions, an optional CV and note** (`recruitment.staff_job`) | `GET /me/jobs/{id}` | recruitment.application.submit (Self, employed and not leaving) | directory, personal | Dean Sheriff (2026-12-10) |
| **Recruitment report (applications, hires, time to hire and offers accepted for a period; by job and source; CSV)** (`recruitment.reports`) | `GET /hr/recruitment/reports` | recruitment.job.manage | — | Dean Sheriff (2026-12-10) |
| **Jobs in the app (open jobs, my applications with Withdraw, a job and applying)** (`app.jobs`) | `app /jobs` | recruitment.application.submit (Self) | directory | Dean Sheriff (2026-12-10) |

## Phase 18

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Tasks in the app (work given to AI agents, by status; tasks left this month)** (`app.tasks`) | `app /tasks` | agents.task.give (GET /api/v1/agents/tasks) | directory | pending |
| **New task in the app (choose an agent, what it should do, photos)** (`app.task_new`) | `app /tasks/new` | agents.task.give | directory | pending |
| **A task in the app (timeline, answering, drafts to confirm, replies to copy or share)** (`app.task`) | `app /tasks/{id}` | agents.task.give (their own tasks only) | directory, personal | pending |
| **Tasks (give an agent a task, with files; your tasks by status)** (`agents.tasks`) | `GET /agents/tasks` | agents.task.give | directory | Dean Sheriff (2026-12-10; files 2026-12-11) |
| **A task (its timeline, answering a question, carrying on, adding more, cancelling, drafts to confirm or discard, what the agent can do)** (`agents.task`) | `GET /agents/tasks/{id}` | agents.task.give (their own tasks only) | directory, personal | Dean Sheriff (2026-12-10) |
| **Agents (each agent's role, job, instructions and on/off; limits; the data note; usage this month)** (`agents.settings`) | `GET /agents/settings` | agents.agent.manage | — | Dean Sheriff (2026-12-10) |

## Phase 19

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Conversations (the list by status, branch, channel and assignee; a chat with its reply box, WhatsApp templates, private notes, assigning and status; the customer panel with their orders, invoices and the bot's memory)** (`conversations.list`) | `GET /conversations` | conversations.chat.read (chats of your branch), conversations.all_branches.read (every chat) | personal | Dean Sheriff (2026-12-20; replying and WhatsApp templates 2026-12-23; customer panel 2026-12-25) |
| **Conversations settings (which inboxes show, their branches, the WhatsApp templates staff may send, the reading token, the webhook address, copy and sync)** (`conversations.settings`) | `GET /conversations/settings` | conversations.settings.manage | sensitive | Dean Sheriff (2026-12-20; WhatsApp templates 2026-12-23) |
| **Customer chats in the app (the Customers side of the Chat tab, by status, searched and filtered)** (`app.customer_chats`) | `app /chat` | conversations.chat.read (chats of your branch), conversations.all_branches.read (every chat) | personal | Dean Sheriff (2026-12-25) |
| **A customer's chat in the app (messages, reply or private note, photos and files, who has it, resolve)** (`app.customer_chat`) | `app /customers/{id}` | conversations.chat.read (chats of your branch), conversations.all_branches.read (every chat) | personal | Dean Sheriff (2026-12-25) |
| **Send a WhatsApp template from the app (choose one, fill in its blanks, check it, send)** (`app.customer_template`) | `app /customers/template/{id}` | conversations.chat.reply on that chat | personal | Dean Sheriff (2026-12-25) |
| **The customer of a chat in the app (orders, invoices, what the bot remembers; link, change or add a customer)** (`app.customer_details`) | `app /customers/details/{id}` | conversations.chat.read (chats of your branch), conversations.all_branches.read (every chat) | personal | Dean Sheriff (2026-12-25) |

## Phase 20

| Screen | Route | Permission | Field classes | Approved by |
|---|---|---|---|---|
| **Checks (the warnings by what was decided, with a check filter and search)** (`checks.list`) | `GET /checks` | checks.money.review | — | Dean Sheriff (2026-12-25) |
| **One warning (what was found, its records, Explain, the decision), and the notice shown on those records' own pages** (`checks.warning`) | `GET /checks/{warning_id}` | checks.money.review | — | Dean Sheriff (2026-12-25) |
| **Check settings (on or off and the morning message, then each area's checks and figures on its own tab)** (`checks.settings`) | `GET /checks/settings` | checks.settings.manage | — | Dean Sheriff (2026-12-25) |
| **Reorder (what will run out before more can arrive, how many to order, and a draft requisition)** (`forecasts.reorder`) | `GET /inventory/reorder` | forecasts.stock.read | — | Dean Sheriff (2026-12-25) |
| **Cash forecast (13 weeks as a line and a list; a week opens to show what's behind it)** (`forecasts.cash`) | `GET /finance/cash-forecast` | forecasts.cash.read | — | Dean Sheriff (2026-12-25) |
| **Customer credit (how each customer pays, what they owe, their limit and a suggested one)** (`forecasts.credit`) | `GET /finance/credit` | finance.credit.manage | — | Dean Sheriff (2026-12-25) |
