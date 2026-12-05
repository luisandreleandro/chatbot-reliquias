USE BDCHK_FORMUFACIL
GO

DROP FUNCTION IF EXISTS dbo.UFN_FORMITEM_DETALLE
GO

CREATE FUNCTION dbo.UFN_FORMITEM_DETALLE(
	@pCodForm INT, @pUsername VARCHAR(60)
)
RETURNS @VRESULT TABLE (
	CodItem INT,
	Correlativo VARCHAR(30),
	FechaRegistro DATETIME,
	CodCampo INT,
	NombreCampo VARCHAR(60),
	EtiquetaCampo VARCHAR(400),
	TipoDato varchar(20),
	Posicion VARCHAR(20),
	Valor VARCHAR(400),
	TieneListaSeleccion VARCHAR(2),
	ValorListaSeleccion VARCHAR(200),
	Grupo varchar(200),
	OrdenGrupo INT,
	OrdenItem INT
)
AS
BEGIN
	IF NOT EXISTS(SELECT cUsername FROM dbo.USUARIOFORMULARIO WHERE eCodForm=@pCodForm AND cUsername=@pUsername AND cUsaChatbot='1')
		RETURN

	INSERT INTO @VRESULT
	SELECT * FROM
	(SELECT A.eCodItem as CodItem, A.cCorrelativo as Correlativo, A.fFechaReg as FechaRegistro,
		C.eCodCampo as CodCampo, C.cNombre as NombreCampo, C.cEtiqueta as EtiquetaCampo,
		C.cTipoDato as TipoDato, IIF(D.cPosicion='HEADER', 'CABECERA','PIE') as Posicion,
		B.cValor as Valor, IIF(E.eCodLista IS NULL, 'NO', 'SI') as TieneListaSeleccion,
		ISNULL(F.cValor, '') as ValorListaSeleccion,
		D.cNombre as Grupo, D.eOrden as OrdenGrupo, C.eOrden as OrdenItem
	FROM dbo.FORMITEM A
	INNER JOIN dbo.FORMITEMCAMPO B ON A.eCodItem=B.eCodItem
	INNER JOIN dbo.FORMCAMPO C ON B.eCodCampo=C.eCodCampo
	INNER JOIN dbo.FORMGRUPOCAMPO D ON C.eCodGrupo=D.eCodGrupo
	LEFT JOIN dbo.CAMPOLISTASELECCION E ON C.eCodCampo=E.eCodCampo
	LEFT JOIN (
		SELECT eCodLista, cCodigo, TRIM(cValor) AS cValor FROM dbo.LISTASELECCIONVAL
		GROUP BY eCodLista, cCodigo, TRIM(cValor)) F ON E.eCodLista=F.eCodLista AND B.cValor=F.cCodigo
	WHERE A.eCodForm=@pCodForm
	AND A.eCodItem IN (SELECT CodItem FROM dbo.UFN_FORMITEM(@pCodForm, @pUsername))
	UNION
	SELECT A.eCodItem as CodItem, A.cCorrelativo as Correlativo, A.fFechaReg as FechaRegistro,
		C.eCodOpcion as CodOpcion, UPPER(LEFT(dbo.UFN_REMOVESPECIALCHARS(C.cNombre),20)) as NombreOpcion,
		C.cNombre as Etiqueta, 'CHECKLIST' as TipoDato, 'CUERPO' as Posicion,
		(CASE B.cValor1 WHEN 'N' THEN 'NO CUMPLE' WHEN 'C' THEN 'CUMPLE' ELSE 'NO APLICA' END) as Valor,
		'NO' as TieneListaSeleccion, '' as ValorListaSeleccion,
		D.cNombre as Grupo, D.eOrden as OrdenGrupo, C.eOrden as OrdenItem
	FROM dbo.FORMITEM A
	INNER JOIN dbo.FORMITEMCUERPO B ON A.eCodItem=B.eCodItem
	INNER JOIN dbo.CUERPOGRUPOOPCION C ON B.eCodOpcion=C.eCodOpcion
	INNER JOIN dbo.CUERPOGRUPO D ON C.eCodGrupo=D.eCodGrupo
	WHERE A.eCodForm=@pCodForm
	AND A.eCodItem IN (SELECT CodItem FROM dbo.UFN_FORMITEM(@pCodForm, @pUsername))) T
	ORDER BY CodItem, Posicion, OrdenGrupo, OrdenItem	
	
	RETURN
END
GO

SELECT * FROM dbo.UFN_FORMITEM_DETALLE(1092, 'mleandro@hypergis.pe') WHERE Correlativo='COM1000000423'
GO