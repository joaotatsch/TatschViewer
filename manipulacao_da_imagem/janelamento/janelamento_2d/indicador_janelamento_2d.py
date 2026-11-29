"""
Módulo indicador visual de janelamento 2D em tempo real integrado ao VTK.
"""
from vtkmodules.vtkRenderingCore import vtkRenderer, vtkTextActor

class IndicadorJanelamento2D:
    """
    Monitora e exibe em tempo real qual o Window Width (WW) e o Window Level (WL)
    do janelamento de cada tela plana do layout, utilizando um vtkTextActor sobreposto.
    """
    def __init__(self, renderer: vtkRenderer):
        self.renderer = renderer
        self.text_actor = vtkTextActor()
        
        # Configura as propriedades visuais do texto (cinza-claro minimalista)
        prop = self.text_actor.GetTextProperty()
        prop.SetFontFamilyToArial()
        prop.SetFontSize(12)
        prop.BoldOn()
        prop.SetColor(0.75, 0.75, 0.75)  # Cinza-claro
        
        # Configura posicionamento dinâmico no canto inferior esquerdo da tela (2% de margem)
        self.text_actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
        self.text_actor.GetPositionCoordinate().SetValue(0.02, 0.02)
        
        # Adiciona o ator de texto à visualização 2D
        self.renderer.AddViewProp(self.text_actor)
        self.atualizar_valores(2000, 400)  # Valores iniciais padrão

    def atualizar_valores(self, largura: float, nivel: float):
        """
        Atualiza o vtkTextActor exibindo a largura (WW) e o nível (WL) da janela ativa.
        A renderização é responsabilidade do controlador/evento chamador (evita double-render).
        """
        self.text_actor.SetInput(f"W: {int(largura)} L: {int(nivel)}")
