"""Tests for walk_times module."""

from walk_times.graph_utils import (
    convert_node_ids_to_rx_indices,
    convert_rx_indices_to_node_ids,
    get_node_mapping,
    nx_to_rustworkx,
)


class TestGraphUtils:
    """Tests for graph_utils module."""

    def test_get_node_mapping(self, sample_graph):
        """Test node mapping creation."""
        nx_id_to_rx_idx, rx_idx_to_nx_id = get_node_mapping(sample_graph)

        assert len(nx_id_to_rx_idx) == 4
        assert len(rx_idx_to_nx_id) == 4
        assert nx_id_to_rx_idx[1] == 0
        assert rx_idx_to_nx_id[0] == 1

        # Test bidirectional mapping
        for nx_id, rx_idx in nx_id_to_rx_idx.items():
            assert rx_idx_to_nx_id[rx_idx] == nx_id

    def test_nx_to_rustworkx(self, sample_graph):
        """Test NetworkX to rustworkx conversion."""
        rx_graph, nx_id_to_rx_idx, rx_idx_to_nx_id = nx_to_rustworkx(
            sample_graph, weight_attr="time"
        )

        assert rx_graph.num_nodes() == 4
        assert rx_graph.num_edges() == 4
        assert len(nx_id_to_rx_idx) == 4
        assert len(rx_idx_to_nx_id) == 4

    def test_nx_to_rustworkx_missing_weight(self, sample_graph):
        """Test conversion with missing weight attributes."""
        # Remove time attribute from one edge
        sample_graph[1][2][0]["time"] = None

        rx_graph, _, _ = nx_to_rustworkx(sample_graph, weight_attr="time", default_weight=2.0)

        # Should still convert successfully with default weight
        assert rx_graph.num_edges() == 4

    def test_convert_node_ids_to_rx_indices(self, sample_rustworkx_graph):
        """Test converting node IDs to rustworkx indices."""
        _, nx_id_to_rx_idx, _ = sample_rustworkx_graph

        node_ids = [1, 2, 3]
        rx_indices = convert_node_ids_to_rx_indices(node_ids, nx_id_to_rx_idx)

        assert len(rx_indices) == 3
        assert rx_indices[0] == nx_id_to_rx_idx[1]
        assert rx_indices[1] == nx_id_to_rx_idx[2]
        assert rx_indices[2] == nx_id_to_rx_idx[3]

    def test_convert_node_ids_to_rx_indices_missing(self, sample_rustworkx_graph):
        """Test conversion with missing node IDs."""
        _, nx_id_to_rx_idx, _ = sample_rustworkx_graph

        node_ids = [1, 999, 3]  # 999 doesn't exist
        rx_indices = convert_node_ids_to_rx_indices(node_ids, nx_id_to_rx_idx)

        # Function skips missing nodes, so only returns indices for nodes that exist
        assert len(rx_indices) == 2  # Only nodes 1 and 3 exist
        assert rx_indices[0] == nx_id_to_rx_idx[1]
        assert rx_indices[1] == nx_id_to_rx_idx[3]

    def test_convert_rx_indices_to_node_ids(self, sample_rustworkx_graph):
        """Test converting rustworkx indices to node IDs."""
        _, _, rx_idx_to_nx_id = sample_rustworkx_graph

        rx_indices = [0, 1, 2]
        nx_ids = convert_rx_indices_to_node_ids(rx_indices, rx_idx_to_nx_id)

        assert len(nx_ids) == 3
        assert nx_ids[0] == rx_idx_to_nx_id[0]
        assert nx_ids[1] == rx_idx_to_nx_id[1]
        assert nx_ids[2] == rx_idx_to_nx_id[2]
