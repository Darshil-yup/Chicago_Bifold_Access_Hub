/**
 * One-off local reverse proxy used ONLY for testing the installed-PWA
 * behavior over a single HTTPS origin (via ngrok).
 *
 * Chrome will only offer a true standalone ("no address bar") install for
 * an HTTPS (or localhost) origin. The Expo web dev server (8081) and the
 * Access Hub API (8000) are two separate plain-HTTP local servers, so
 * fetch() calls from an HTTPS-tunneled frontend page to the plain-HTTP
 * Hub would be blocked as mixed content. This proxy puts both behind one
 * port so a single ngrok tunnel gives one HTTPS origin for everything:
 *   /api/*, /health  -> Access Hub  (localhost:8000)
 *   everything else  -> Expo web    (localhost:8081)
 *
 * Not part of the app or its deploy — safe to delete after testing.
 */
const http = require('http');

const PORT = 9000;
const HUB_TARGET = { host: 'localhost', port: 8000 };
const WEB_TARGET = { host: 'localhost', port: 8081 };

function proxy(req, res, target) {
    const proxyReq = http.request(
        {
            host: target.host,
            port: target.port,
            path: req.url,
            method: req.method,
            headers: req.headers,
        },
        (proxyRes) => {
            res.writeHead(proxyRes.statusCode || 502, proxyRes.headers);
            proxyRes.pipe(res, { end: true });
        }
    );
    proxyReq.on('error', (err) => {
        res.writeHead(502, { 'Content-Type': 'text/plain' });
        res.end('Proxy error reaching ' + target.host + ':' + target.port + ' — ' + err.message);
    });
    req.pipe(proxyReq, { end: true });
}

const server = http.createServer((req, res) => {
    const isHub = req.url.startsWith('/api') || req.url.startsWith('/health');
    proxy(req, res, isHub ? HUB_TARGET : WEB_TARGET);
});

server.listen(PORT, () => {
    console.log(`[pwa-test-proxy] listening on http://localhost:${PORT}`);
    console.log(`[pwa-test-proxy] /api* and /health -> Hub (${HUB_TARGET.port}), everything else -> Expo web (${WEB_TARGET.port})`);
});
