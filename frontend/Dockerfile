# Dockerfile pour le frontend React
FROM node:18-alpine

WORKDIR /app

# Copier les fichiers de configuration
COPY package*.json ./
COPY craco.config.js ./

# Installer les dépendances avec --legacy-peer-deps pour résoudre les conflits
# Nettoyer le cache npm et installer
RUN npm cache clean --force && \
    npm install --legacy-peer-deps

# Installer ajv et ajv-keywords explicitement (compatibilité requise)
RUN npm install ajv@^8.12.0 ajv-keywords@^5.1.0 --legacy-peer-deps

# Copier le reste du code
COPY . .

# Exposer le port
EXPOSE 3000

# Variables d'environnement pour React
ENV CHOKIDAR_USEPOLLING=true
ENV WATCHPACK_POLLING=true

# Commande pour démarrer l'application
CMD ["npm", "start"]
