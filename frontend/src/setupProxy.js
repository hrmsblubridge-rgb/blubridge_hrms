// Dev/preview only: mirrors the production static-site rewrite
// /documents/* → backend /api/documents/view/*
const { createProxyMiddleware } = require('http-proxy-middleware');

module.exports = function setupProxy(app) {
  app.use(createProxyMiddleware('/documents', {
    target: 'http://localhost:8001',
    changeOrigin: true,
    pathRewrite: { '^/documents': '/api/documents/view' },
  }));
};
