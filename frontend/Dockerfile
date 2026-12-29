FROM node:20-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json .
RUN npm ci

COPY . .
ARG VITE_FIREBASE_AUTH=false
ENV VITE_FIREBASE_AUTH=${VITE_FIREBASE_AUTH}
RUN npm run build

FROM nginx:alpine

COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
