import type { ComponentType } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth/AuthContext";
import { Layout, pagePath } from "./components/Layout";
import { Loading, Notice, PageHeader } from "./components/ui";
import { AccountPage, ChangePasswordScreen } from "./pages/AccountPage";
import { AutomationPage } from "./pages/AutomationPage";
import { CommandCentrePage } from "./pages/CommandCentrePage";
import { MailPage } from "./pages/MailPage";
import { FsRoutingMasterPage, HoRoutingMasterPage } from "./pages/RoutingMasterPage";
import { EmployeeReportPage, ReportsPage } from "./pages/ReportsPage";
import { LoginPage, UnavailablePage } from "./pages/LoginPage";
import { PayrollDashboardPage } from "./pages/payroll/PayrollDashboardPage";
import { PayrollPolicyPage } from "./pages/payroll/PayrollPolicyPage";
import { PayrollRunPage } from "./pages/payroll/PayrollRunPage";
import { PayslipsPage } from "./pages/payroll/PayslipsPage";
import { SalaryMasterPage } from "./pages/payroll/SalaryMasterPage";
import { PayrollCheckPage, PayrollSalaryPage, TimesheetsPage } from "./pages/PocketReportsPages";
import { ApiModePage } from "./pages/ApiModePage";
import { ApiCoveragePage } from "./pages/ApiCoveragePage";
import { SalesAutomationPage, SalesEmployeePage, SalesReportPage } from "./sales/more";
import { SalesCalibrationPage, SalesCasesPage, SalesMapPage } from "./sales/geo";
import { SalesPhotosPage } from "./sales/photos";
import { SalesMailPage, SalesSettingsPage, SalesUpload } from "./sales/pages";
import { SettingsPage } from "./pages/SettingsPage";
import { UploadPage } from "./pages/UploadPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { Workforce360ChecksPage } from "./pages/workforce360/ChecksPage";
import { Workforce360ImportPage } from "./pages/workforce360/ImportPage";
import { Workforce360OverviewPage } from "./pages/workforce360/OverviewPage";
import { Workforce360RegisterPage } from "./pages/workforce360/RegisterPage";
import { Workforce360WorkersPage } from "./pages/workforce360/WorkersPage";

// Routes exist only for screens the API lists for this user; the API checks permissions on every call.
const SCREENS: Record<string, ComponentType> = {
  "command-centre": CommandCentrePage,
  upload: UploadPage,
  mail: MailPage,
  employees: HoRoutingMasterPage,
  automation: AutomationPage,
  reports: ReportsPage,
  "employee-report": EmployeeReportPage,
  settings: SettingsPage,
  payroll: PayrollDashboardPage,
  "payroll-run": PayrollRunPage,
  "payroll-master": SalaryMasterPage,
  "payroll-payslips": PayslipsPage,
  "payroll-policy": PayrollPolicyPage,
  "payroll-salary": PayrollSalaryPage,
  "payroll-check": PayrollCheckPage,
  "api-mode": ApiCoveragePage,
  "api-mode-settings": ApiModePage,
  timesheets: TimesheetsPage,
  analytics: AnalyticsPage,
  workforce360: Workforce360OverviewPage,
  "workforce360-register": Workforce360RegisterPage,
  "workforce360-workers": Workforce360WorkersPage,
  "workforce360-checks": Workforce360ChecksPage,
  "workforce360-import": Workforce360ImportPage,
  "sales-upload": SalesUpload,
  "sales-mail": SalesMailPage,
  "sales-cases": SalesCasesPage,
  "sales-calibration": SalesCalibrationPage,
  "sales-photos": SalesPhotosPage,
  "sales-map": SalesMapPage,
  "sales-report": SalesReportPage,
  "sales-employee": SalesEmployeePage,
  "sales-automation": SalesAutomationPage,
  "sales-routing": FsRoutingMasterPage,
  "sales-settings": SalesSettingsPage,
};

function NotFoundPage() {
  return (
    <>
      <PageHeader title="Page not available" />
      <Notice kind="warn">This page does not exist or you do not have access to it.</Notice>
    </>
  );
}

export function App() {
  const { me, loading, needsSignIn, unavailable } = useAuth();

  if (loading) {
    return (
      <div className="splash">
        <Loading />
      </div>
    );
  }
  if (!me) {
    if (needsSignIn) return <LoginPage />;
    return <UnavailablePage message={unavailable ?? "The service is not reachable."} />;
  }
  if (me.must_change_password) return <ChangePasswordScreen />;   // bootstrap / reset: nothing else until changed

  const start = me.navigation.find((p) => p.slug === "command-centre") ?? me.navigation.find((p) => !p.hidden);
  const startPath = start ? pagePath(start) : "/account";

  return (
    <Routes>
      <Route index element={<Navigate to={startPath} replace />} />
      <Route path="modules" element={<Navigate to={startPath} replace />} />
      <Route element={<Layout />}>
        {me.navigation.map((page) => {
          const Screen = SCREENS[page.slug];
          return Screen ? <Route key={page.slug} path={pagePath(page)} element={<Screen />} /> : null;
        })}
        {me.auth_mode === "local" && <Route path="account" element={<AccountPage />} />}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
