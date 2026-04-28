from fastapi import APIRouter
from services.firestore_service import db
from services.cascade_engine import cascade_engine

router = APIRouter(prefix="/graph", tags=["graph"])

@router.get("/nodes")
async def get_nodes():
    await cascade_engine.ensure_initialized()
    nodes = await db.get_all_nodes()
    return {"nodes": nodes, "total": len(nodes)}

@router.get("/edges")
async def get_edges():
    await cascade_engine.ensure_initialized()
    edges = await db.get_all_edges()
    return {"edges": edges, "total": len(edges)}

@router.get("/summary")
async def get_graph_summary():
    await cascade_engine.ensure_initialized()
    return {
        "total_nodes": len(cascade_engine.nodes),
        "total_edges": len(cascade_engine.edges),
        "node_types": {},
        "nodes_with_downstream": len(cascade_engine.adjacency),
    }
