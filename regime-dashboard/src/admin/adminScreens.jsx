import MarketingAdmin from "../components/MarketingAdmin.jsx";
import AdminLogins from "./AdminLogins.jsx";
import AdminHome from "./AdminHome.jsx";
import AdminPayments from "./AdminPayments.jsx";
import AdminAsaas from "./AdminAsaas.jsx";
import AdminPlans from "./AdminPlans.jsx";
import AdminPublications from "./AdminPublications.jsx";
import AdminPreview from "./AdminPreview.jsx";
import AdminPerformance from "./AdminPerformance.jsx";
import AdminCaptionTexts from "./AdminCaptionTexts.jsx";
import AdminInstagramSettings from "./AdminInstagramSettings.jsx";
import AdminSitemap from "./AdminSitemap.jsx";

// Componente de cada tela de ADMIN_PAGES (por key). "charts" é o painel raiz e não entra aqui.
// "home" é a raiz da área administrativa (/admin), que não é item da barra.
export const ADMIN_SCREENS = {
    home: AdminHome,
    marketing: AdminPublications,
    marketingPreview: AdminPreview,
    marketingCreate: MarketingAdmin,
    marketingTexts: AdminCaptionTexts,
    users: AdminLogins,
    performance: AdminPerformance,
    payments: AdminPayments,
    plans: AdminPlans,
    paymentsAsaas: AdminAsaas,
    marketingSettings: AdminInstagramSettings,
    sitemap: AdminSitemap,
};
