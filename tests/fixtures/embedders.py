from backend.retrieval.embedding import E5_DIMENSION, E5_REVISION


class DummyEmbedder:
    revision = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    dimension = 384

    def encode_query(self, text: str) -> list[float]:
        return [0.1] * 384

    def encode_passages(self, texts: list[str]) -> list[list[float]]:
        return [[0.1] * 384 for _ in texts]


class RealTestEmbedder:
    revision = E5_REVISION
    dimension = E5_DIMENSION

    def encode_query(self, text: str) -> list[float]:
        # Simple deterministic vector based on text
        vec = [0.0] * E5_DIMENSION
        if "拉麵" in text or "美食" in text:
            vec[0] = 1.0
        elif "鐵塔" in text or "景點" in text:
            vec[1] = 1.0
        else:
            vec[2] = 1.0
        return vec

    def encode_passages(self, texts: list[str]) -> list[list[float]]:
        return [self.encode_query(t) for t in texts]
