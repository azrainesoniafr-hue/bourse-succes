# Dockerfile pour le frontend React
FROM node:18-alpine

WORKDIR /app

# Copier les fichiers de configuration
COPY package.json package-lock.json ./
COPY craco.config.js ./

# Installer les dépendances de manière déterministe
RUN npm cache clean --force && \
    npm ci --legacy-peer-deps

# Copier le reste du code
COPY . .

# Exposer le port
EXPOSE 3000

# Variables d'environnement pour React
ENV CHOKIDAR_USEPOLLING=true
ENV WATCHPACK_POLLING=true

# Commande pour démarrer l'application
CMD ["npm", "start"]
