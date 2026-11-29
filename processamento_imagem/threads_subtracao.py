# -*- coding: utf-8 -*-
import gc
import logging
import sys
import time
from typing import Any, Tuple

import numpy as np
import SimpleITK as sitk
from PyQt6.QtCore import QThread, pyqtSignal

from core.volume_bridge import sitk_to_vtk_and_numpy
from processamento_imagem.subtracao_ossea import OperadorSubtracaoOssea

logger = logging.getLogger(__name__)

_FLOAT32_MAX: float = float(np.finfo(np.float32).max)


class ThreadSubtracaoLenta(QThread):
    progresso_sinal = pyqtSignal(int, float)
    log_sinal = pyqtSignal(str)
    virtual_sinal = pyqtSignal(object, object, str)  # vtk_image, sitk_image, nome_serie
    concluido_sinal = pyqtSignal(str)
    erro_sinal = pyqtSignal(str)

    def __init__(self, sitk_sem_contraste: sitk.Image, sitk_angio: sitk.Image) -> None:
        super().__init__()
        self.sitk_sem_contraste = sitk_sem_contraste
        self.sitk_angio = sitk_angio
        self._cancelado = False

    def cancelar(self) -> None:
        self._cancelado = True

    def run(self) -> None:
        try:
            self.log_sinal.emit("Carregando imagens da memória...")
            fixed_image = sitk.Cast(self.sitk_angio, sitk.sitkFloat32)
            moving_image = sitk.Cast(self.sitk_sem_contraste, sitk.sitkFloat32)

            self.log_sinal.emit("Configurando Registro de Imagem...")
            registration_method = sitk.ImageRegistrationMethod()
            registration_method.SetMetricAsMeanSquares()
            registration_method.SetMetricSamplingStrategy(registration_method.RANDOM)
            registration_method.SetMetricSamplingPercentage(0.10)

            registration_method.SetShrinkFactorsPerLevel(shrinkFactors=[4, 2, 1])
            registration_method.SetSmoothingSigmasPerLevel(smoothingSigmas=[2, 1, 0])
            registration_method.SmoothingSigmasAreSpecifiedInPhysicalUnitsOn()

            registration_method.SetInterpolator(sitk.sitkLinear)
            registration_method.SetOptimizerAsRegularStepGradientDescent(
                learningRate=1.0, minStep=1e-4, numberOfIterations=100
            )
            registration_method.SetOptimizerScalesFromPhysicalShift()

            initial_transform = sitk.CenteredTransformInitializer(
                fixed_image,
                moving_image,
                sitk.Euler3DTransform(),
                sitk.CenteredTransformInitializerFilter.GEOMETRY,
            )
            registration_method.SetInitialTransform(initial_transform, inPlace=False)

            def command_iteration() -> None:
                if self._cancelado:
                    registration_method.StopRegistration()
                    return
                it = registration_method.GetOptimizerIteration()
                val = registration_method.GetMetricValue()
                self.progresso_sinal.emit(it, val)

            registration_method.AddCommand(sitk.sitkIterationEvent, command_iteration)

            self.log_sinal.emit("Iniciando Otimização (Alinhamento 3D)...")
            final_transform = registration_method.Execute(fixed_image, moving_image)
            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            self.log_sinal.emit("Realizando Resampling...")
            resampled_moving = sitk.Resample(
                moving_image,
                fixed_image,
                final_transform,
                sitk.sitkLinear,
                0.0,
                moving_image.GetPixelID(),
            )

            self.log_sinal.emit("Criando Máscara Óssea (Threshold)...")
            mask_osso = sitk.BinaryThreshold(
                resampled_moving, lowerThreshold=150.0, upperThreshold=3000.0, insideValue=1, outsideValue=0
            )

            self.log_sinal.emit("Dilatando Máscara (Margem de Segurança)...")
            mask_osso_dilatada = sitk.BinaryDilate(mask_osso, [2, 2, 2])

            self.log_sinal.emit("Zerar Osso na Fase Angio-TC...")
            angio_sem_osso = sitk.MaskNegated(fixed_image, mask_osso_dilatada)

            self.log_sinal.emit("Zerar Osso na Fase Sem Contraste...")
            resampled_moving_sem_osso = sitk.MaskNegated(resampled_moving, mask_osso_dilatada)

            self.log_sinal.emit("Executando Subtração Final (Tecidos Moles)...")
            subtracted_image = sitk.Subtract(angio_sem_osso, resampled_moving_sem_osso)

            self.log_sinal.emit("Aplicando Limpeza Agressiva (Partes Moles)...")
            dsa_result = sitk.Threshold(
                subtracted_image, lower=50.0, upper=_FLOAT32_MAX, outsideValue=-1024.0
            )
            dsa_result = sitk.Cast(dsa_result, sitk.sitkInt16)

            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            self.log_sinal.emit("Convertendo para formato VTK...")
            vtk_image, _np_array, _geom = sitk_to_vtk_and_numpy(dsa_result)

            self.log_sinal.emit("Concluído!")
            self.virtual_sinal.emit(vtk_image, dsa_result, "Série Virtual: [SUB] Lenta (Gabarito)")
        except Exception as exc:
            logger.exception("Erro em ThreadSubtracaoLenta: %s", exc)
            self.erro_sinal.emit(str(exc))


class ThreadSubtracaoRapida(QThread):
    progresso_sinal = pyqtSignal(int, float)
    log_sinal = pyqtSignal(str)
    virtual_sinal = pyqtSignal(object, object, str)
    erro_sinal = pyqtSignal(str)

    def __init__(self, sitk_image: sitk.Image) -> None:
        super().__init__()
        self.sitk_image = sitk_image

    def run(self) -> None:
        try:
            self.log_sinal.emit("Iniciando Subtração Rápida (Core-Bone Shielding)...")
            img_original = self.sitk_image

            self.log_sinal.emit("Isolando núcleo de osso cortical (> 400 HU)...")
            mask_osso_duro = sitk.BinaryThreshold(
                img_original, lowerThreshold=400.0, upperThreshold=3000.0, insideValue=1, outsideValue=0
            )

            self.log_sinal.emit("Expandindo escudo ósseo (cobrindo esponjoso)...")
            mask_osso_dilatado = sitk.BinaryDilate(mask_osso_duro, [2, 2, 2])
            del mask_osso_duro
            gc.collect()

            self.log_sinal.emit("Removendo ossos da imagem original...")
            img_sem_osso = sitk.MaskNegated(img_original, mask_osso_dilatado)
            del mask_osso_dilatado
            gc.collect()

            self.log_sinal.emit("Limpando partes moles e ar (< 120 HU)...")
            resultado_sitk = sitk.Threshold(
                img_sem_osso, lower=120.0, upper=float(sys.float_info.max), outsideValue=-1024.0
            )
            del img_sem_osso
            gc.collect()

            self.log_sinal.emit("Convertendo para formato VTK...")
            vtk_image, _np_array, _geom = sitk_to_vtk_and_numpy(resultado_sitk)

            self.log_sinal.emit("Concluído!")
            self.virtual_sinal.emit(vtk_image, resultado_sitk, "Série Virtual: [SUB] Rápida (Máscara Cortical)")
        except Exception as exc:
            logger.exception("Erro em ThreadSubtracaoRapida: %s", exc)
            self.erro_sinal.emit(str(exc))


class ThreadSubtracaoSemente(QThread):
    progresso_sinal = pyqtSignal(int, str)
    log_sinal = pyqtSignal(str)
    virtual_sinal = pyqtSignal(object, object, str)
    erro_sinal = pyqtSignal(str)

    def __init__(self, sitk_image_input: sitk.Image, seed_index: Tuple[int, int, int]) -> None:
        super().__init__()
        self.sitk_image_input = sitk_image_input
        self.seed_index = seed_index
        self._cancelado = False

    def cancelar(self) -> None:
        self._cancelado = True

    def run(self) -> None:
        try:
            self.log_sinal.emit("Iniciando Subtração Guiada por Semente...")
            img_original = self.sitk_image_input
            sz = img_original.GetSize()
            seed_x = max(0, min(int(self.seed_index[0]), max(0, sz[0] - 1)))
            seed_y = max(0, min(int(self.seed_index[1]), max(0, sz[1] - 1)))
            seed_z = max(0, min(int(self.seed_index[2]), max(0, sz[2] - 1)))

            self.progresso_sinal.emit(10, "Calculando escudo ósseo cortical...")
            mask_osso = sitk.BinaryThreshold(img_original, lowerThreshold=500.0, upperThreshold=3000.0)
            mask_osso_dil = sitk.BinaryDilate(mask_osso, [1, 1, 1])
            img_sem_osso = sitk.MaskNegated(img_original, mask_osso_dil)
            del mask_osso, mask_osso_dil
            gc.collect()

            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            img_suavizada = sitk.SmoothingRecursiveGaussian(img_sem_osso, sigma=0.5)

            self.progresso_sinal.emit(40, "Inundando árvore vascular a partir da semente...")
            rg_filter = sitk.ConnectedThresholdImageFilter()
            rg_filter.SetLower(90.0)
            rg_filter.SetUpper(500.0)
            rg_filter.SetReplaceValue(1)
            rg_filter.AddSeed((seed_x, seed_y, seed_z))

            mask_vasos = rg_filter.Execute(img_suavizada)
            del img_suavizada
            gc.collect()

            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            self.progresso_sinal.emit(70, "Refinando capilares e colaterais...")
            mask_vasos = sitk.BinaryDilate(mask_vasos, [1, 1, 1])

            img_final = sitk.Mask(img_original, mask_vasos)
            del mask_vasos
            gc.collect()

            resultado_final = sitk.Threshold(
                img_final, lower=50.0, upper=32767.0, outsideValue=-1024.0
            )
            del img_final
            gc.collect()

            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            self.progresso_sinal.emit(100, "Finalizando reconstrução 3D...")
            vtk_image, _np_array, _geom = sitk_to_vtk_and_numpy(resultado_final)

            self.log_sinal.emit("Subtração Guiada Concluída!")
            self.virtual_sinal.emit(vtk_image, resultado_final, "Série Virtual: [SUB] Guiada (Semente)")
        except Exception as exc:
            logger.exception("Erro em ThreadSubtracaoSemente: %s", exc)
            self.erro_sinal.emit(str(exc))


class ThreadSubtracaoOssea(QThread):
    resultado = pyqtSignal(object)
    erro = pyqtSignal(str)

    def __init__(self, sitk_image: sitk.Image) -> None:
        super().__init__()
        self.sitk_image = sitk_image

    def run(self) -> None:
        try:
            operador = OperadorSubtracaoOssea()
            resultado_img = operador.executar_subtracao_rapida(self.sitk_image)
            self.resultado.emit(resultado_img)
        except Exception as exc:
            logger.exception("Erro em ThreadSubtracaoOssea: %s", exc)
            self.erro.emit(str(exc))


class ThreadExtracaoVascularRMRapida(QThread):
    progresso_sinal = pyqtSignal(int, str)
    log_sinal = pyqtSignal(str)
    virtual_sinal = pyqtSignal(object, object, str)
    erro_sinal = pyqtSignal(str)

    def __init__(self, sitk_image: sitk.Image, seed_index: Tuple[int, int, int]) -> None:
        super().__init__()
        self.sitk_image = sitk_image
        self.seed_index = seed_index
        self._cancelado = False

    def cancelar(self) -> None:
        self._cancelado = True

    def run(self) -> None:
        try:
            self.log_sinal.emit("Iniciando Subtração Guiada MRA (Anti-Leaking)...")
            t0_global = time.perf_counter()

            self.progresso_sinal.emit(10, "Isolando cavidade central (Erosão)...")
            shrink = sitk.ShrinkImageFilter()
            shrink.SetShrinkFactor(2)
            img_small = shrink.Execute(self.sitk_image)

            max_val = float(sitk.GetArrayViewFromImage(img_small).max())
            mask_small = sitk.BinaryThreshold(img_small, lowerThreshold=15.0, upperThreshold=max_val)
            mask_small = sitk.BinaryFillhole(mask_small)
            mask_small_erodida = sitk.BinaryErode(mask_small, [6, 6, 6])

            resampler = sitk.ResampleImageFilter()
            resampler.SetReferenceImage(self.sitk_image)
            resampler.SetInterpolator(sitk.sitkNearestNeighbor)
            mask_erodida = resampler.Execute(mask_small_erodida)
            cerebro_isolado = sitk.Mask(self.sitk_image, mask_erodida)

            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            self.progresso_sinal.emit(30, "Calculando Limiar Superior Vascular...")
            array_cerebro = sitk.GetArrayViewFromImage(cerebro_isolado)
            array_validos = array_cerebro[array_cerebro > 0]
            thresh_value = float(np.percentile(array_validos, 91.0)) if len(array_validos) > 0 else 0.0
            max_value = float(array_cerebro.max())

            self.progresso_sinal.emit(50, "Crescimento Engaiolado de Região (Anti-Leaking)...")
            sz_mr = cerebro_isolado.GetSize()
            seed_x = max(0, min(int(self.seed_index[0]), max(0, sz_mr[0] - 1)))
            seed_y = max(0, min(int(self.seed_index[1]), max(0, sz_mr[1] - 1)))
            seed_z = max(0, min(int(self.seed_index[2]), max(0, sz_mr[2] - 1)))
            semente = (seed_x, seed_y, seed_z)

            seed_intensity_caged = float(cerebro_isolado.GetPixel(seed_x, seed_y, seed_z))
            if seed_intensity_caged >= thresh_value:
                lower_bound = thresh_value
            else:
                p90 = float(np.percentile(array_validos, 90.0)) if len(array_validos) > 0 else 0.0
                lower_bound = max(seed_intensity_caged * 0.95, p90)

            if seed_intensity_caged < lower_bound:
                self.log_sinal.emit("⚠️ Semente caiu fora do cérebro ou em área apagada. Clique mais ao centro!")

            vasos_mask = sitk.ConnectedThreshold(
                cerebro_isolado, seedList=[semente], lower=lower_bound, upper=max_value, replaceValue=1
            )

            self.progresso_sinal.emit(85, "Aplicando Corte Final...")
            resultado_final_sitk = sitk.Mask(self.sitk_image, vasos_mask)
            logger.info("Extração vascular MRA concluída em %.2fs", time.perf_counter() - t0_global)

            self.progresso_sinal.emit(95, "Convertendo para formato VTK...")
            vtk_image, np_array, _geom = sitk_to_vtk_and_numpy(resultado_final_sitk)

            min_val = float(np.min(np_array))
            p99_9 = float(np.percentile(np_array, 99.9))
            if p99_9 > min_val:
                ww = p99_9 - min_val
                wl = min_val + (ww / 2.0)
                vtk_image._mr_windowing = (ww, wl)

            if self._cancelado:
                self.erro_sinal.emit("CANCELADO")
                return

            self.progresso_sinal.emit(100, "Concluído!")
            self.log_sinal.emit("Subtração Guiada MR Concluída!")
            self.virtual_sinal.emit(vtk_image, resultado_final_sitk, "Série Virtual: [SUB MR] MRA Rápida (Semente)")
        except Exception as exc:
            logger.exception("Erro em ThreadExtracaoVascularRMRapida: %s", exc)
            self.erro_sinal.emit(str(exc))
