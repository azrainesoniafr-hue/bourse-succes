"""
Script pour réinitialiser la configuration des stratégies
et ajouter SMC_ICT_BEST dans MongoDB
"""

import asyncio
from motor.motor_asyncio import AsyncIOMotorClient
from datetime import datetime, timezone
import os

# MongoDB configuration
MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://localhost:27017")
DATABASE_NAME = os.getenv("DATABASE_NAME", "msi_meta5_db")

async def reset_strategies_config():
    """Réinitialise la configuration des stratégies pour inclure SMC_ICT_BEST"""
    
    print("="*80)
    print("RÉINITIALISATION DE LA CONFIGURATION DES STRATÉGIES")
    print("="*80)
    
    # Connexion MongoDB
    print(f"\n[1] Connexion à MongoDB: {MONGODB_URL}")
    client = AsyncIOMotorClient(MONGODB_URL)
    db = client[DATABASE_NAME]
    
    try:
        # Tester la connexion
        await client.admin.command('ping')
        print("   ✅ Connexion MongoDB réussie")
    except Exception as e:
        print(f"   ❌ Erreur connexion MongoDB: {e}")
        print("\n⚠️  Assurez-vous que MongoDB est démarré")
        return
    
    # Configuration avec SMC_ICT_BEST
    print("\n[2] Mise à jour de la configuration des stratégies")
    
    new_config = {
        "enabled_strategies": {
            "SMC_ICT": True,
            "SMC_ICT_BOOST": False,
            "SMC_ICT_BEST": False,  # Ajout de SMC_ICT_BEST
            "ORB": True,
            "Swing": True,
            "MovingAverage": False,
            "RSI": True,
            "MACD": False,
            "SupportResistance": True,
            "PriceAction": True,
            "SupplyDemand": True,
            "Scalping": False,
            "Fibonacci": False
        },
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    # Supprimer l'ancienne configuration
    result_delete = await db.live_strategies.delete_many({})
    print(f"   ✅ Ancienne configuration supprimée ({result_delete.deleted_count} documents)")
    
    # Insérer la nouvelle configuration
    result_insert = await db.live_strategies.insert_one(new_config)
    print(f"   ✅ Nouvelle configuration insérée (ID: {result_insert.inserted_id})")
    
    # Vérifier
    print("\n[3] Vérification de la configuration")
    config_check = await db.live_strategies.find_one({}, {"_id": 0})
    
    if config_check and "enabled_strategies" in config_check:
        strategies = config_check["enabled_strategies"]
        print(f"   ✅ Configuration vérifiée: {len(strategies)} stratégies")
        
        print("\n   Stratégies disponibles:")
        for strategy, enabled in strategies.items():
            status = "✅ Activée" if enabled else "⚪ Désactivée"
            emoji = "🥇" if strategy == "SMC_ICT_BEST" else "📊"
            print(f"      {emoji} {strategy:20s} : {status}")
        
        # Vérifier que SMC_ICT_BEST est bien présente
        if "SMC_ICT_BEST" in strategies:
            print("\n   ✅✅✅ SMC_ICT_BEST est maintenant disponible ! ✅✅✅")
        else:
            print("\n   ❌ SMC_ICT_BEST n'est pas dans la configuration")
    else:
        print("   ❌ Erreur: Configuration non trouvée")
    
    # Fermer la connexion
    client.close()
    
    print("\n" + "="*80)
    print("CONFIGURATION RÉINITIALISÉE AVEC SUCCÈS")
    print("="*80)
    print("""
✅ SMC_ICT_BEST ajoutée à la liste des stratégies
✅ Configuration MongoDB mise à jour

📝 Prochaines étapes:
   1. Redémarrer le serveur backend (si nécessaire)
   2. Actualiser la page web http://localhost:3000/live-trading
   3. SMC_ICT_BEST devrait maintenant apparaître dans Strategy Controls
   4. Activer SMC_ICT_BEST et sauvegarder

🚀 Vous pourrez ensuite utiliser la stratégie !
    """)

if __name__ == "__main__":
    asyncio.run(reset_strategies_config())



