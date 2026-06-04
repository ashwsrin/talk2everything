FROM node:20-alpine AS base

# Install dependencies only when needed
FROM base AS builder
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json* ./

# Registry/proxy controls for enterprise environments
ARG NPM_REGISTRY=
ARG NPM_STRICT_SSL=true
ARG NPM_TOKEN=
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
  && npm config set strict-ssl "$NPM_STRICT_SSL" \
  && npm config set replace-registry-host always \
  && if [ -n "$NPM_TOKEN" ] && [ -n "$NPM_REGISTRY" ]; then \
       REG_HOST="$(echo "$NPM_REGISTRY" | sed -E 's#^https?://##' | sed -E 's#/$##')"; \
       npm config set "//${REG_HOST}/:_authToken" "$NPM_TOKEN"; \
     fi

# Install dependencies from lockfile (includes devDependencies required for build)
RUN if [ -f package-lock.json ]; then npm ci --no-audit --fund=false; else echo "Lockfile not found." && exit 1; fi

COPY . .

# Disable telemetry during build
ENV NEXT_TELEMETRY_DISABLED=1

# Set default API URL for Docker network so rewrites compile correctly
ARG API_URL
ENV API_URL=$API_URL

# Build the app
RUN npm run build

# Production image, copy all the files and run next
FROM base AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

COPY --from=builder /app/public ./public

# Set the correct permission for prerender cache
RUN mkdir .next
RUN chown nextjs:nodejs .next

# Automatically leverage output traces to reduce image size
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

ENV HOSTNAME=0.0.0.0
ENV PORT=3001

EXPOSE $PORT

CMD ["node", "server.js"]
