# -*- coding: utf-8 -*-
"""
Testes automatizados da Fase A do Registro Anatômico do Atlas Educativo
(`processamento_imagem/registro_atlas.py`, `core/atlas_engine.py`, `ui/atlas_sidebar.py`,
`controladores/gerenciador_atlas.py`).
"""
from __future__ import annotations

import ast
import time
from pathlib import Path
from typing import Any, List, Tuple

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkRenderer

from core.atlas_catalog import (
    LAYER_ARTERIAL,
    LAYER_ASPECTS,
    LAYER_NEURO_PENFIELD,
    list_layer_structures,
)
from core.atlas_engine import AtlasEngine
from core.atlas_mni_builder import carregar_mascaras_mni152, gerar_template_intracraniano_mni152
from core.task_runner import CancellationToken, TaskCancelledError, TaskRunner
from core.volume_bridge import VolumeBundle, VolumeGeometry
from navegacao.navegacao_2d import Navegador2D
from processamento_imagem.registro_atlas import (
    AtlasRegistrationCache,
    mni_array_para_sitk,
    registrar_atlas_rigido_afim,
)
from ui.atlas_sidebar import (
    ALIGNMENT_MODE_ANATOMICAL,
    ALIGNMENT_MODE_ELASTIC,
    ALIGNMENT_MODE_FAST,
    AtlasEducationalSidebar,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _dice(a: np.ndarray, b: np.ndarray) -> float:
    aa = np.asarray(a, dtype=bool)
    bb = np.asarray(b, dtype=bool)
    denom = int(np.count_nonzero(aa)) + int(np.count_nonzero(bb))
    if denom == 0:
        return 0.0
    return float(2.0 * np.count_nonzero(aa & bb) / denom)


def _gerar_volume_sintetico_deformado(
    *,
    rot_z_deg: float = 16.0,
    rot_x_deg: float = 8.0,
    scales: Tuple[float, float, float] = (0.90, 1.08, 0.94),
    translation_lps: Tuple[float, float, float] = (-16.0, 14.0, -10.0),
    modality: str = "CT",
) -> Tuple[np.ndarray, VolumeGeometry, np.ndarray, np.ndarray]:
    """
    Gera um volume sintético CT ou MR rotacionado, transladado e escalado a partir do template MNI152,
    retornando `(volume_np, geometry, gt_brain_bool, gt_aspects_uint8)`.
    """
    import SimpleITK as sitk

    tpl = gerar_template_intracraniano_mni152()
    masks = carregar_mascaras_mni152()
    tpl_sitk = mni_array_para_sitk(tpl)
    brain_sitk = mni_array_para_sitk((tpl > 0.05).astype(np.uint8))
    aspects_sitk = mni_array_para_sitk(masks[LAYER_ASPECTS])

    gt_tx = sitk.AffineTransform(3)
    gt_tx.SetCenter((0.0, 14.0, 12.0))
    rz = np.deg2rad(rot_z_deg)
    rx = np.deg2rad(rot_x_deg)
    mat_z = np.array([[np.cos(rz), -np.sin(rz), 0.0], [np.sin(rz), np.cos(rz), 0.0], [0.0, 0.0, 1.0]])
    mat_x = np.array([[1.0, 0.0, 0.0], [0.0, np.cos(rx), -np.sin(rx)], [0.0, np.sin(rx), np.cos(rx)]])
    mat = (mat_z @ mat_x @ np.diag(scales)).ravel().tolist()
    gt_tx.SetMatrix(mat)
    gt_tx.SetTranslation(translation_lps)

    ref_size = (128, 128, 96)
    ref_sp = (2.0, 2.0, 2.0)
    ref_orig = (-128.0, -128.0, -84.0)
    ref_dir = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

    pat_tpl = sitk.GetArrayFromImage(
        sitk.Resample(tpl_sitk, ref_size, gt_tx, sitk.sitkLinear, ref_orig, ref_sp, ref_dir, 0.0, sitk.sitkFloat32)
    )
    gt_brain = (
        sitk.GetArrayFromImage(
            sitk.Resample(brain_sitk, ref_size, gt_tx, sitk.sitkNearestNeighbor, ref_orig, ref_sp, ref_dir, 0, sitk.sitkUInt8)
        )
        > 0
    )
    gt_aspects = sitk.GetArrayFromImage(
        sitk.Resample(aspects_sitk, ref_size, gt_tx, sitk.sitkNearestNeighbor, ref_orig, ref_sp, ref_dir, 0, sitk.sitkUInt8)
    )
    geom = VolumeGeometry.create(ref_sp, ref_orig, ref_dir)

    if modality.upper() == "CT":
        vol = np.full(pat_tpl.shape, -1000, dtype=np.int16)
        vol[gt_brain] = np.clip((pat_tpl[gt_brain] - 0.15) / 0.85 * 85.0, 4.0, 82.0).astype(np.int16)
        # Adiciona mesa de tomógrafo posterior (160 HU) — deve ser rejeitada pelo isolamento intracraniano
        vol[:, 114:122, 16:112] = 160
        return vol, geom, gt_brain, gt_aspects

    rng = np.random.default_rng(7)
    vol_mr = rng.uniform(0.0, 120.0, size=pat_tpl.shape).astype(np.float32)
    vol_mr[gt_brain] = 600.0 + pat_tpl[gt_brain] * 3400.0
    return vol_mr, geom, gt_brain, gt_aspects


def test_registro_atlas_importacao_simpleitk_estritamente_lazy() -> None:
    """Garante zero import top-level de SimpleITK em `registro_atlas.py` e `mascara_intracraniana.py`."""
    pkg_dir = Path(__file__).resolve().parent.parent / "processamento_imagem"
    for fname in ("registro_atlas.py", "mascara_intracraniana.py"):
        src = pkg_dir / fname
        tree = ast.parse(src.read_text(encoding="utf-8"), filename=str(src))
        for node in tree.body:
            if isinstance(node, ast.Import):
                assert all(alias.name != "SimpleITK" for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "SimpleITK"


def test_registro_ct_rotacionado_transladado_escalado_melhora_dice_e_preserva_rotulos() -> None:
    """
    Volume CT rotacionado (16°/8°), transladado e escalado com mesa posterior:
    - Deve retornar `sitk.CompositeTransform` (Rígido + Afim pronto para Fase B B-Spline).
    - Deve melhorar significativamente a sobreposição (Dice) em relação ao não registrado.
    - Deve preservar exatamente os rótulos inteiros `uint8` (`sitkNearestNeighbor`) e rejeitar a mesa.
    """
    import SimpleITK as sitk

    ct, geom, gt_brain, _gt_aspects = _gerar_volume_sintetico_deformado(modality="CT")
    tpl = gerar_template_intracraniano_mni152()
    masks = carregar_mascaras_mni152()
    mni_brain = (tpl > 0.05).astype(np.uint8)

    # Baseline sem registro (identidade em espaço LPS)
    unreg_brain = (
        sitk.GetArrayFromImage(
            sitk.Resample(
                mni_array_para_sitk(mni_brain),
                (128, 128, 96),
                sitk.Transform(),
                sitk.sitkNearestNeighbor,
                geom.origin_lps,
                geom.spacing,
                geom.direction_lps,
                0,
                sitk.sitkUInt8,
            )
        )
        > 0
    )
    dice_before = _dice(unreg_brain, gt_brain)

    progresso_eventos: List[int] = []
    res = registrar_atlas_rigido_afim(
        ct,
        geom,
        modality="CT",
        progress_cb=lambda cur, _tot, _msg: progresso_eventos.append(cur),
    )

    assert isinstance(res.composite_transform, sitk.CompositeTransform)
    assert res.composite_transform.GetNumberOfTransforms() >= 1
    assert res.elapsed_ms > 0.0
    assert progresso_eventos and progresso_eventos[-1] == 100

    proj_brain = res.get_or_project_mask("_brain_eval", mni_brain) > 0
    dice_after = _dice(proj_brain, gt_brain)
    assert dice_after > dice_before + 0.15, f"Dice não melhorou o suficiente: {dice_before:.3f} -> {dice_after:.3f}"
    assert dice_after >= 0.88, f"Dice final abaixo do esperado: {dice_after:.3f}"

    # Mesa posterior (iy 114..122) não deve receber rótulos do Atlas
    assert int(np.count_nonzero(proj_brain[:, 114:122, 16:112])) == 0

    # Projeção NearestNeighbor das 3 camadas preserva IDs inteiros exatos no grid da série
    for layer_id in (LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL):
        proj = res.get_or_project_mask(layer_id, masks[layer_id])
        assert proj.dtype == np.uint8
        assert proj.shape == ct.shape
        valid_ids = {0} | {s.label_id for s in list_layer_structures(layer_id)}
        found_ids = set(np.unique(proj).tolist())
        assert found_ids.issubset(valid_ids), f"IDs interpolados indevidamente em {layer_id}: {found_ids - valid_ids}"
        assert len(found_ids) > 4

    # Round-trip de consulta no AtlasEngine com offsets manuais AP/SI/RL
    eng = AtlasEngine()
    eng.definir_registro_anatomico(res)
    centro_m2 = eng.obter_centro_mundo_estrutura(LAYER_ASPECTS, 6, hemisphere_sign=-1.0)
    assert centro_m2 is not None
    hit = eng.consultar_ponto_mundo(centro_m2, layer_id=LAYER_ASPECTS)
    assert hit is not None and hit.structure.code == "M2"

    eng.ajustar_offsets(offset_ap_mm=4.0, offset_si_mm=-3.0, offset_rl_mm=5.0)
    centro_m2_shifted = eng.obter_centro_mundo_estrutura(LAYER_ASPECTS, 6, hemisphere_sign=-1.0)
    assert centro_m2_shifted is not None
    assert centro_m2_shifted[0] == pytest.approx(centro_m2[0] + 5.0, abs=1e-3)
    assert centro_m2_shifted[1] == pytest.approx(centro_m2[1] + 4.0, abs=1e-3)
    assert centro_m2_shifted[2] == pytest.approx(centro_m2[2] - 3.0, abs=1e-3)


def test_registro_mr_foreground_melhora_sobreposicao() -> None:
    """Valida normalização robusta + isolamento de foreground em MR e melhora de Dice."""
    vol_mr, geom, gt_brain, _ = _gerar_volume_sintetico_deformado(
        rot_z_deg=-12.0,
        rot_x_deg=6.0,
        scales=(1.05, 0.94, 1.04),
        translation_lps=(12.0, -10.0, 8.0),
        modality="MR",
    )
    mni_brain = (gerar_template_intracraniano_mni152() > 0.05).astype(np.uint8)
    res = registrar_atlas_rigido_afim(vol_mr, geom, modality="MR")
    proj_brain = res.get_or_project_mask("_brain_mr", mni_brain) > 0
    dice_after = _dice(proj_brain, gt_brain)
    assert dice_after >= 0.85, f"Dice MR abaixo do esperado: {dice_after:.3f}"


def test_cancelamento_cooperativo_aborta_registro_no_callback() -> None:
    """Cancelar o `CancellationToken` durante as iterações deve acionar `StopRegistration` e levantar `TaskCancelledError`."""
    ct, geom, _, _ = _gerar_volume_sintetico_deformado(modality="CT")
    token = CancellationToken()

    def _cb(cur: int, _tot: int, _msg: str) -> None:
        if cur >= 28:
            token.cancel()

    t0 = time.perf_counter()
    with pytest.raises(TaskCancelledError):
        registrar_atlas_rigido_afim(ct, geom, modality="CT", token=token, progress_cb=_cb)
    assert (time.perf_counter() - t0) < 3.0


def test_cache_sessao_sidebar_e_controlador_assincrono(qapp: QApplication) -> None:
    """
    Valida integração ponta a ponta:
    - `AtlasRegistrationCache` LRU por `series_key`.
    - Seletor de modo + progresso não-bloqueante + botão Cancelar + ajuste AP/SI/RL na sidebar.
    - `GerenciadorAtlas` rodando registro fora da main thread via `TaskRunner` e trocando de camada instantaneamente via cache.
    """
    from controladores.gerenciador_atlas import GerenciadorAtlas

    # 1. Cache LRU
    cache = AtlasRegistrationCache(max_entries=2)
    ct, geom, _, _ = _gerar_volume_sintetico_deformado(rot_z_deg=10.0, rot_x_deg=0.0, modality="CT")
    bundle = VolumeBundle(series_key="serie_teste_atlas_01", series_uid="1.2.3.4", np_array=ct, geometry=geom, metadata={"Modality": "CT"})

    # 2. Sidebar controles Phase A + Phase B (3 modos + SpinBox escuro)
    sidebar = AtlasEducationalSidebar()
    assert sidebar.combo_alinhamento.count() == 3
    assert sidebar.combo_alinhamento.itemData(0) == ALIGNMENT_MODE_ELASTIC
    assert sidebar.combo_alinhamento.itemData(1) == ALIGNMENT_MODE_ANATOMICAL
    assert sidebar.combo_alinhamento.itemData(2) == ALIGNMENT_MODE_FAST
    assert sidebar.combo_alinhamento.currentData() == ALIGNMENT_MODE_ANATOMICAL
    assert "background-color: #1a2230" in sidebar.spin_ap.styleSheet()
    assert "background-color: #1a2230" in sidebar.spin_si.styleSheet()
    assert "background-color: #1a2230" in sidebar.spin_rl.styleSheet()
    assert hasattr(sidebar, "spin_rl") and hasattr(sidebar, "btn_cancelar_reg") and hasattr(sidebar, "progress_reg")

    sidebar.atualizar_status_registro("Registrando...", em_andamento=True, progresso=45)
    assert sidebar.progress_reg.isHidden() is False
    assert sidebar.btn_cancelar_reg.isHidden() is False
    assert sidebar.progress_reg.value() == 45
    sidebar.atualizar_status_registro("Concluído", em_andamento=False, progresso=100)
    assert sidebar.progress_reg.isHidden() is True
    assert sidebar.btn_cancelar_reg.isHidden() is True

    # 3. Controlador assíncrono com TaskRunner real
    nav2d = Navegador2D()
    rnds = {"Axial": vtkRenderer(), "Coronal": vtkRenderer(), "Sagital": vtkRenderer()}
    nav2d.configurar_mpr(bundle.vtk_image, rnds)

    class _FakeHost:
        def __init__(self) -> None:
            self.vtk_image_ativa = bundle.vtk_image
            self._np_view_ref = bundle.np_array
            self._prop_dicom_ref = {"Modality": "CT"}
            self.atlas_sidebar = sidebar
            self.dock_atlas = None
            self.btn_atlas = None
            self.task_runner = TaskRunner()
            self.coordenador_navegacao = type("Nav", (), {"navegador_2d": nav2d, "navegador_3d": type("N3D", (), {"is_configurado": staticmethod(lambda: False)})()})()
            self.coordenador_exibicao = None

    host = _FakeHost()
    ga = GerenciadorAtlas(host)  # type: ignore[arg-type]
    try:
        ga.alternar_modo_atlas(True)
        deadline = time.perf_counter() + 20.0
        while ga._engine.anatomical_registration is None and time.perf_counter() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

        reg_ref: Any = ga._engine.anatomical_registration
        assert reg_ref is not None
        assert ga._reg_cache.get(("serie_teste_atlas_01", ALIGNMENT_MODE_ANATOMICAL)) is reg_ref

        # Alternância entre camadas reutiliza o cache de sessão instantaneamente (sem re-registrar)
        t_switch = time.perf_counter()
        ga.definir_camada(LAYER_ASPECTS)
        ga.definir_camada(LAYER_ARTERIAL)
        ga.definir_camada(LAYER_NEURO_PENFIELD)
        assert (time.perf_counter() - t_switch) < 2.0
        assert ga._engine.anatomical_registration is reg_ref
        assert set(reg_ref.projected_masks.keys()) >= {LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL}

        # Ajuste manual AP/SI/RL desloca o overlay instantaneamente
        orig_antes = ga._overlay._vtk_mask.GetOrigin()
        ga.ajustar_offsets(offset_ap_mm=6.0, offset_si_mm=-4.0, offset_rl_mm=8.0)
        orig_depois = ga._overlay._vtk_mask.GetOrigin()
        assert orig_depois[0] == pytest.approx(orig_antes[0] + 8.0, abs=1e-3)
        assert orig_depois[1] == pytest.approx(orig_antes[1] + 6.0, abs=1e-3)
        assert orig_depois[2] == pytest.approx(orig_antes[2] - 4.0, abs=1e-3)

        # LRU cache eviction check + cache separado por (series_key, alignment_mode)
        cache.put(("k1", ALIGNMENT_MODE_ANATOMICAL), reg_ref)
        cache.put(("k1", ALIGNMENT_MODE_ELASTIC), reg_ref)
        assert len(cache) == 2
        cache.put(("k2", ALIGNMENT_MODE_ANATOMICAL), reg_ref)
        assert len(cache) == 2 and cache.get(("k1", ALIGNMENT_MODE_ANATOMICAL)) is None
        assert cache.get(("k1", ALIGNMENT_MODE_ELASTIC)) is reg_ref

        # Alternar para modo rápido desativa o registro anatômico sem erro
        ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
        assert ga._engine.anatomical_registration is None
        # Voltar para modo anatômico reutiliza o cache da sessão instantaneamente!
        ga.definir_modo_alinhamento(ALIGNMENT_MODE_ANATOMICAL)
        assert ga._engine.anatomical_registration is reg_ref
    finally:
        ga.alternar_modo_atlas(False)
        host.task_runner.shutdown()
        sidebar.close()
        qapp.processEvents()


def _gerar_ct_nao_linear_com_calota() -> Tuple[np.ndarray, VolumeGeometry, np.ndarray]:
    """Gera CT com deformação elástica B-Spline, líquor ventricular (-2 HU), calota óssea (950 HU) e seios/ar (-1000 HU)."""
    import SimpleITK as sitk

    tpl = gerar_template_intracraniano_mni152()
    tpl_sitk = mni_array_para_sitk(tpl)
    brain_sitk = mni_array_para_sitk((tpl > 0.05).astype(np.uint8))

    ref_size, ref_sp = (128, 128, 96), (2.0, 2.0, 2.0)
    ref_orig, ref_dir = (-128.0, -128.0, -84.0), (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    ref_img = sitk.Image(ref_size, sitk.sitkFloat32)
    ref_img.SetOrigin(ref_orig)
    ref_img.SetSpacing(ref_sp)
    ref_img.SetDirection(ref_dir)

    aff = sitk.AffineTransform(3)
    aff.SetCenter((0.0, 14.0, 12.0))
    rz = np.deg2rad(10.0)
    aff.SetMatrix([np.cos(rz), -np.sin(rz), 0.0, np.sin(rz), np.cos(rz), 0.0, 0.0, 0.0, 1.0])
    aff.SetTranslation((-10.0, 8.0, -6.0))

    bs_gt = sitk.BSplineTransformInitializer(ref_img, [4, 4, 4], 3)
    params = np.zeros(len(bs_gt.GetParameters()), dtype=np.float64)
    n_pts = len(params) // 3
    idx = 0
    for iz in range(7):
        for iy in range(7):
            for ix in range(7):
                yn, zn, xn = (iy - 3.0) / 3.0, (iz - 3.0) / 3.0, (ix - 3.0) / 3.0
                params[idx] = 14.0 * (yn * yn - 0.35) + 6.0 * (zn * xn)
                params[n_pts + idx] = 12.0 * (xn * xn - 0.35)
                params[2 * n_pts + idx] = 10.0 * (yn * xn)
                idx += 1
    bs_gt.SetParameters(params.tolist())
    gt_comp = sitk.CompositeTransform(3)
    gt_comp.AddTransform(aff)
    gt_comp.AddTransform(bs_gt)

    pat_tpl = sitk.GetArrayFromImage(sitk.Resample(tpl_sitk, ref_size, gt_comp, sitk.sitkLinear, ref_orig, ref_sp, ref_dir, 0.0, sitk.sitkFloat32))
    gt_brain = sitk.GetArrayFromImage(sitk.Resample(brain_sitk, ref_size, gt_comp, sitk.sitkNearestNeighbor, ref_orig, ref_sp, ref_dir, 0, sitk.sitkUInt8)) > 0

    brain_s = sitk.GetImageFromArray(gt_brain.astype(np.uint8))
    brain_s.CopyInformation(ref_img)
    skull_ring = (sitk.GetArrayFromImage(sitk.BinaryDilate(brain_s, (4, 4, 3))) > 0) & (~gt_brain)
    ct = np.full(pat_tpl.shape, -1000, dtype=np.int16)
    ct[skull_ring] = 950
    ct[gt_brain] = np.clip((pat_tpl[gt_brain] - 0.15) / 0.85 * 82.0 - 2.0, -2.0, 82.0).astype(np.int16)
    ct[:, 114:122, 16:112] = 160
    return ct, VolumeGeometry.create(ref_sp, ref_orig, ref_dir), gt_brain


def test_fase_b_bspline_elastico_limites_seguros_recorte_e_cancelamento() -> None:
    """
    Valida Fase B:
    - Refinamento elástico B-Spline (`4×4×4`) acoplado ao `CompositeTransform` (`>= 3` transforms).
    - Bounds de deslocamento respeitados (`<= max_bspline_disp_mm`).
    - Dice alto (`>= 0.90`) em deformação não-linear e não inferior ao Rígido+Afim.
    - Preservação exata de rótulos inteiros (`NearestNeighbor`) e **zero** vazamento em osso (`> 300 HU`) ou ar (`< -500 HU`).
    - Fallback limpo de centroide (`linear_transform`) no `AtlasEngine` e cancelamento cooperativo na etapa B-Spline.
    """
    import SimpleITK as sitk

    ct, geom, gt_brain = _gerar_ct_nao_linear_com_calota()
    masks = carregar_mascaras_mni152()
    mni_brain = (gerar_template_intracraniano_mni152() > 0.05).astype(np.uint8)

    res_lin = registrar_atlas_rigido_afim(ct, geom, modality="CT", include_bspline=False)
    dice_lin = _dice(res_lin.get_or_project_mask("_b", mni_brain) > 0, gt_brain)

    res_el = registrar_atlas_rigido_afim(ct, geom, modality="CT", include_bspline=True, max_bspline_disp_mm=10.0)
    assert res_el.used_bspline is True
    assert isinstance(res_el.composite_transform, sitk.CompositeTransform)
    assert res_el.composite_transform.GetNumberOfTransforms() >= 3

    bs_sub = res_el.composite_transform.GetNthTransform(res_el.composite_transform.GetNumberOfTransforms() - 1)
    assert float(np.max(np.abs(bs_sub.GetParameters()))) <= 10.0 + 1e-4

    proj_el = res_el.get_or_project_mask("_b", mni_brain) > 0
    dice_el = _dice(proj_el, gt_brain)
    assert dice_el >= 0.90, f"Dice elástico abaixo do esperado: {dice_el:.4f}"
    assert dice_el >= dice_lin - 0.005

    # Recorte anatômico pós-registro: ZERO rótulo sobre osso (> 300 HU) ou ar (< -500 HU)
    proj_aspects = res_el.get_or_project_mask(LAYER_ASPECTS, masks[LAYER_ASPECTS])
    valid_ids = {0} | {s.label_id for s in list_layer_structures(LAYER_ASPECTS)}
    assert set(np.unique(proj_aspects).tolist()).issubset(valid_ids)
    assert int(np.count_nonzero((proj_aspects > 0) & (ct > 300))) == 0
    assert int(np.count_nonzero((proj_aspects > 0) & (ct < -500))) == 0

    # `AtlasEngine` resolve centroide mesmo com `BSplineTransform` não-invertível via fallback linear
    eng = AtlasEngine()
    eng.definir_registro_anatomico(res_el)
    centro_m2 = eng.obter_centro_mundo_estrutura(LAYER_ASPECTS, 6, hemisphere_sign=-1.0)
    assert centro_m2 is not None

    # Cancelamento cooperativo durante o estágio B-Spline (>= 66%)
    token = CancellationToken()

    def _cancel_bspline(cur: int, _tot: int, _msg: str) -> None:
        if cur >= 66:
            token.cancel()

    with pytest.raises(TaskCancelledError):
        registrar_atlas_rigido_afim(ct, geom, modality="CT", include_bspline=True, token=token, progress_cb=_cancel_bspline)


def test_registro_ct_realista_com_pescoco_e_rinofaringe_sem_vazamento_base_cranio() -> None:
    """
    Usa o template CT MNI152 real (`scct` em HU) estendido inferiormente com pescoço, partes
    moles faríngeas, via aérea (-950 HU), mesa (170 HU) e rotação/translação:
    - Valida registro CT-to-CT Rígido+Afim e Elástico B-Spline (`Dice >= 0.88`).
    - Garante ZERO vazamento abaixo da base do crânio / rinofaringe (`z_pat < z_foramen_gt - 4 mm`),
      em osso (`> 300 HU`) ou em seios aéreos (`< -500 HU`).
    """
    import SimpleITK as sitk
    from core.atlas_mni_builder import carregar_brain_mask_mni152, carregar_template_ct_hu_mni152

    ct_real = carregar_template_ct_hu_mni152().astype(np.float32)
    bm_real = carregar_brain_mask_mni152() > 0
    masks = carregar_mascaras_mni152()

    # Estende inferiormente 32 mm (16 fatias) com pescoço + rinofaringe + mesa
    ct_ext = np.pad(ct_real, ((16, 0), (0, 0), (0, 0)), constant_values=-1024.0)
    bm_ext = np.pad(bm_real, ((16, 0), (0, 0), (0, 0)), constant_values=False)
    yy, xx = np.ogrid[:109, :91]
    for kz in range(20):
        neck = ((yy - 44) ** 2 / 24 ** 2 + (xx - 45) ** 2 / 22 ** 2) <= 1.0
        air_bg = ct_ext[kz] < -500.0
        ct_ext[kz][neck & air_bg] = 42.0
        ct_ext[kz][((yy - 54) ** 2 / 4 ** 2 + (xx - 45) ** 2 / 5 ** 2) <= 1.0] = -950.0
    ct_ext[:, 10:15, 10:80] = 170.0  # mesa posterior

    img_src = sitk.GetImageFromArray(ct_ext)
    img_src.SetSpacing((2.0, 2.0, 2.0))
    img_src.SetOrigin((90.0, 126.0, -104.0))
    img_src.SetDirection((-1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0))
    bm_src = sitk.GetImageFromArray(bm_ext.astype(np.uint8))
    bm_src.CopyInformation(img_src)

    tx = sitk.Euler3DTransform()
    tx.SetCenter((0.0, 14.0, 12.0))
    tx.SetRotation(np.deg2rad(5.0), 0.0, np.deg2rad(10.0))
    tx.SetTranslation((-8.0, 6.0, -4.0))

    ref_size, ref_sp = (112, 120, 104), (2.0, 2.0, 2.0)
    ref_orig, ref_dir = (-112.0, -120.0, -110.0), (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    pat_ct = np.rint(
        sitk.GetArrayFromImage(sitk.Resample(img_src, ref_size, tx, sitk.sitkLinear, ref_orig, ref_sp, ref_dir, -1024.0, sitk.sitkFloat32))
    ).astype(np.int16)
    gt_brain = sitk.GetArrayFromImage(
        sitk.Resample(bm_src, ref_size, tx, sitk.sitkNearestNeighbor, ref_orig, ref_sp, ref_dir, 0, sitk.sitkUInt8)
    ) > 0
    geom = VolumeGeometry.create(ref_sp, ref_orig, ref_dir)

    mni_bm = carregar_brain_mask_mni152()
    res_lin = registrar_atlas_rigido_afim(pat_ct, geom, modality="CT", include_bspline=False)
    res_el = registrar_atlas_rigido_afim(pat_ct, geom, modality="CT", include_bspline=True)
    dice_lin = _dice(res_lin.get_or_project_mask("_bm", mni_bm) > 0, gt_brain)
    dice_el = _dice(res_el.get_or_project_mask("_bm", mni_bm) > 0, gt_brain)
    assert dice_lin >= 0.88, f"Dice CT-to-CT Rígido+Afim baixo: {dice_lin:.4f}"
    assert dice_el >= 0.88, f"Dice CT-to-CT Elástico baixo: {dice_el:.4f}"

    gt_min_z = int(np.min(np.where(gt_brain)[0]))
    for layer_id in (LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL):
        proj = res_el.get_or_project_mask(layer_id, masks[layer_id])
        assert int(np.count_nonzero(proj[: max(0, gt_min_z - 3)])) == 0, f"{layer_id} vazou abaixo do forame magno"
        assert int(np.count_nonzero((proj > 0) & (pat_ct > 300))) == 0, f"{layer_id} vazou sobre osso"
        assert int(np.count_nonzero((proj > 0) & (pat_ct < -500))) == 0, f"{layer_id} vazou sobre ar/seios"


def test_mesencefalo_continuo_e_planos_obliquos_tronco_mni152() -> None:
    """
    Valida no ativo real `assets/atlas_mni152.npz`:
    - Presença anatômica contínua de `[MESENC]` (15) no plano sagital mediano (`x = 0 mm`),
      fazendo fronteira direta com `[TAL]` (14) superiormente e `[PONTE]` (16) inferiormente.
    - `[BULBO]` (17) contínuo abaixo da ponte até o forame magno (`z >= -56 mm`) sem vazamento inferior.
    - Inclinação oblíqua anatômica nos limites pontomesencefálico e bulbopontino (mais altos
      posteriormente e mais baixos anteriormente junto ao clivo).
    """
    from core.atlas_mni_builder import carregar_mascaras_mni152

    neuro = carregar_mascaras_mni152()[LAYER_NEURO_PENFIELD]
    mid = neuro[:, :, 45]  # plano sagital mediano x = 0 mm

    def _adj4(a: np.ndarray, b: np.ndarray) -> bool:
        return bool(
            np.any(a[:-1, :] & b[1:, :])
            or np.any(a[1:, :] & b[:-1, :])
            or np.any(a[:, :-1] & b[:, 1:])
            or np.any(a[:, 1:] & b[:, :-1])
        )

    assert int(np.count_nonzero(mid == 15)) >= 40
    assert int(np.count_nonzero(mid == 17)) >= 40
    assert _adj4(mid == 15, mid == 14), "MESENC não faz fronteira contínua com TAL no plano mediano"
    assert _adj4(mid == 15, mid == 16), "MESENC não faz fronteira contínua com PONTE no plano mediano"
    assert _adj4(mid == 16, mid == 17), "PONTE não faz fronteira contínua com BULBO no plano mediano"
    assert int(np.count_nonzero(neuro[:8])) == 0  # zero rótulos abaixo do forame magno (z < -56 mm)

    # Inclinação oblíqua: porção anterior (y maior) desce em Z em relação à porção posterior
    z_coords = -72.0 + np.arange(91, dtype=np.float32) * 2.0
    m_z, m_y = np.where(mid == 15)
    p_z, p_y = np.where(mid == 16)
    b_z, b_y = np.where(mid == 17)
    assert float(np.mean(z_coords[m_z[m_y <= int(np.median(m_y))]])) > float(
        np.mean(z_coords[m_z[m_y > int(np.median(m_y))]])
    )
    assert float(np.mean(z_coords[b_z[b_y <= int(np.median(b_y))]])) > float(
        np.mean(z_coords[b_z[b_y > int(np.median(b_y))]])
    )
    assert float(np.max(z_coords[p_z])) > float(np.min(z_coords[p_z]))
