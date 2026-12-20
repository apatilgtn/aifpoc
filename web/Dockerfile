FROM node:20-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Not secrets: public client ID, tenant ID and API scope.
ARG VITE_AUTH_MODE=entra
ARG VITE_ENTRA_TENANT_ID=""
ARG VITE_ENTRA_CLIENT_ID=""
ARG VITE_ENTRA_API_SCOPE=""
RUN npx vite build

# Unprivileged nginx: runs as non-root, listens on 8080, renders /etc/nginx/templates at start.
FROM nginxinc/nginx-unprivileged:1.27-alpine
ENV ORCHESTRATOR_URL=http://ca-chat-orchestrator
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 8080
