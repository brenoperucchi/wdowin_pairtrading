import { useEffect, useState } from "react";
import { adminCall } from "../admin/adminApi";
import { configureNotices } from "../utils/marketingCaption";

// Busca uma vez os avisos salvos em Marketing > Textos da legenda e os aplica à montagem da legenda.
// Devolve um número que muda quando os avisos chegam, para quem monta a legenda recalcular. Falha de rede: fica o padrão.
export function useCaptionNotices() {
    const [version, setVersion] = useState(0);
    useEffect(() => {
        let alive = true;
        adminCall("/marketing/caption-texts")
            .then((r) => { if (alive) { configureNotices(r.notices); setVersion((v) => v + 1); } })
            .catch(() => {});
        return () => { alive = false; };
    }, []);
    return version;
}
