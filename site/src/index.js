// Página provisória: serve para ligar o repositório à Cloudflare. Não recebe nem guarda dado nenhum.
export default {
  async fetch() {
    const html = `<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Portão remoto</title>
<body style="font-family:system-ui;margin:2rem;line-height:1.5">
<h1>Portão remoto</h1><p>Conexão com a Cloudflare funcionando. O painel ainda está em construção.</p></body></html>`;
    return new Response(html, { headers: { "content-type": "text/html; charset=utf-8" } });
  },
};
